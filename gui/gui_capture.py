#!/usr/bin/env python3
"""gui_capture.py -- MEWracle's own pictures, taken without the screen.

Two kinds of picture, and neither is a screenshot:

* A 3-D view's still is READ BACK FROM VTK (`vtk_image`): the render window
  draws into its own framebuffer, so a menu, a dialog or a tooltip over the
  view can never be in it. This is what the plan means by "the app's own
  renderer". The embedded viewer is another process and saves its own frame
  (viewer_embed's `snap` command); the two in-process previews (the G-code
  page's picture and the Scaffold designer's) are read back here.

* An interface picture is the WINDOW PAINTING ITSELF into an off-screen
  bitmap (`grab_window`, Win32 PrintWindow with PW_RENDERFULLCONTENT). It
  needs no focus, does not raise the window, and is the window's own pixels
  even when something covers it. Other top-level windows (dialogs, tips)
  are not part of it. OpenGL drawn straight into a Tk frame (the G-code
  page's GPU-direct picture) may not reach PrintWindow, so `paste_gl` puts
  the VTK read-back there, keeping the boxes that float over the picture.

The PrintWindow grab and the "what floats above this frame" walk are taken
from tools/capture_ui.py (`_grab_window` :387, `_RECT`/`_BMIH` :126,
`PW_RENDERFULLCONTENT` :120, `_above` :275), cut down to what a running app
needs: no forced repaint (the window is on a visible desktop) and no window
regions. Off Windows the window grab returns None and only VTK stills are
taken."""

import ctypes
import sys

IS_WINDOWS = sys.platform == "win32"
if IS_WINDOWS:
    import ctypes.wintypes as wt

    PW_RENDERFULLCONTENT = 0x00000002      # tools/capture_ui.py:120

    class _RECT(ctypes.Structure):
        _fields_ = [("left", wt.LONG), ("top", wt.LONG),
                    ("right", wt.LONG), ("bottom", wt.LONG)]

    class _BMIH(ctypes.Structure):
        _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG),
                    ("biHeight", wt.LONG),
                    ("biPlanes", wt.WORD), ("biBitCount", wt.WORD),
                    ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                    ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                    ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]

OUTLINE_RGB = (255, 32, 160)        # magenta: no theme colour is near it
OUTLINE_PX = 3


def _frame_hwnd(top):
    """The top-level FRAME handle, not the client area (capture_ui
    `_hwnd_of`: the client handle gives a frame-offset image)."""
    try:
        return int(top.wm_frame(), 16)
    except Exception:  # noqa: BLE001
        return top.winfo_id()


def grab_window(top):
    """(image, (left, top)) for the top-level window `top`, painted into an
    off-screen bitmap; the pair is the frame's screen origin, so a widget at
    screen (x, y) is at (x - left, y - top) in the image. None off Windows
    or when the window has no extent."""
    if not IS_WINDOWS:
        return None
    from PIL import Image
    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
    hwnd = _frame_hwnd(top)
    rect = _RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w, h = rect.right - rect.left, rect.bottom - rect.top
    if w <= 0 or h <= 0:
        return None
    hdc = user32.GetWindowDC(hwnd)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    gdi32.SelectObject(mem, bmp)
    try:
        if not user32.PrintWindow(hwnd, mem, PW_RENDERFULLCONTENT):
            return None
        bi = _BMIH()
        bi.biSize = ctypes.sizeof(_BMIH)
        bi.biWidth, bi.biHeight = w, -h        # negative height = top-down rows
        bi.biPlanes, bi.biBitCount = 1, 32
        buf = ctypes.create_string_buffer(w * h * 4)
        gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bi), 0)
        img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1
                               ).convert("RGB")
        return img, (rect.left, rect.top)
    finally:
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(hwnd, hdc)


def vtk_image(render_window):
    """A PIL image of what `render_window` shows, rendered fresh and read
    back from its own framebuffer. None if it has never drawn."""
    try:
        if render_window is None or render_window.GetNeverRendered():
            return None
        import vtk
        from vtk.util import numpy_support
        from PIL import Image
        f = vtk.vtkWindowToImageFilter()
        f.SetInput(render_window)
        f.ReadFrontBufferOff()
        f.ShouldRerenderOn()
        f.Update()
        data = f.GetOutput()
        w, h, _d = data.GetDimensions()
        if w < 2 or h < 2:
            return None
        arr = numpy_support.vtk_to_numpy(data.GetPointData().GetScalars())
        return Image.fromarray(arr.reshape(h, w, -1)[::-1, :, :3].copy(), "RGB")
    except Exception:  # noqa: BLE001 -- a view torn down mid-shot
        return None


def camera_numbers(renderer):
    """The camera as numbers, or None. Rounded so a settled camera compares
    equal to itself."""
    try:
        cam = renderer.GetActiveCamera()
        r = lambda v: [round(float(x), 5) for x in v]   # noqa: E731
        return {"position": r(cam.GetPosition()),
                "focal_point": r(cam.GetFocalPoint()),
                "view_up": r(cam.GetViewUp()),
                "view_angle": round(float(cam.GetViewAngle()), 4),
                "parallel": bool(cam.GetParallelProjection()),
                "parallel_scale": round(float(cam.GetParallelScale()), 5)}
    except Exception:  # noqa: BLE001
        return None


def camera_moved(a, b, rel=1e-3):
    """True when two camera_numbers differ by more than a redraw's jitter:
    a shift of 0.1 % of the viewing distance, a 0.01 degree zoom, a flipped
    projection. A refit that lands 1e-4 mm away is not a move."""
    if a is None or b is None:
        return a is not b
    if a["parallel"] != b["parallel"]:
        return True
    dist = sum((p - f) ** 2 for p, f in zip(a["position"],
                                             a["focal_point"])) ** 0.5
    tol = rel * max(dist, 1e-9)
    for k in ("position", "focal_point"):
        if max(abs(x - y) for x, y in zip(a[k], b[k])) > tol:
            return True
    if max(abs(x - y) for x, y in zip(a["view_up"], b["view_up"])) > rel:
        return True
    if abs(a["view_angle"] - b["view_angle"]) > 0.01:
        return True
    scale = max(a["parallel_scale"], 1e-9)
    return abs(a["parallel_scale"] - b["parallel_scale"]) > rel * scale


def widget_rect(widget, origin):
    """`widget`'s rectangle in a grab whose frame origin is `origin`."""
    x = widget.winfo_rootx() - origin[0]
    y = widget.winfo_rooty() - origin[1]
    return (x, y, x + widget.winfo_width(), y + widget.winfo_height())


def _above(widget, box):
    """Screen rects of the mapped widgets stacked above `widget` inside its
    top-level that overlap `box` (capture_ui `_above`, without regions)."""
    tk_ = widget.tk
    top = str(widget.winfo_toplevel())
    host = str(widget)
    out, node = [], top
    while node != host:
        kids = [str(c) for c in tk_.call("winfo", "children", node)]
        nxt = next((k for k in kids
                    if host == k or host.startswith(k + ".")), None)
        if nxt is None:
            break
        for k in kids[kids.index(nxt) + 1:]:
            try:
                if (str(tk_.call("winfo", "toplevel", k)) != top
                        or not int(tk_.call("winfo", "ismapped", k))):
                    continue
                x, y = int(tk_.call("winfo", "rootx", k)), \
                    int(tk_.call("winfo", "rooty", k))
                r = (x, y, x + int(tk_.call("winfo", "width", k)),
                     y + int(tk_.call("winfo", "height", k)))
            except Exception:  # noqa: BLE001 -- gone mid-walk
                continue
            r = (max(r[0], box[0]), max(r[1], box[1]),
                 min(r[2], box[2]), min(r[3], box[3]))
            if r[0] < r[2] and r[1] < r[3]:
                out.append(r)
        node = nxt
    return out


def paste_gl(img, origin, host, gl):
    """Paste `gl` (a VTK read-back) over `host`'s rectangle in the grab,
    then put back the pieces of widgets floating above `host`."""
    try:
        if gl is None or not host.winfo_ismapped():
            return
        x, y = host.winfo_rootx(), host.winfo_rooty()
        w, h = host.winfo_width(), host.winfo_height()
        if w < 2 or h < 2:
            return
        box = (x, y, x + w, y + h)
        keep = [(img.crop((a - origin[0], b - origin[1],
                           c - origin[0], d - origin[1])),
                 (a - origin[0], b - origin[1]))
                for a, b, c, d in _above(host, box)]
        img.paste(gl.resize((w, h)), (x - origin[0], y - origin[1]))
        for piece, at in keep:
            img.paste(piece, at)
    except Exception:  # noqa: BLE001 -- the plain grab still stands
        return


def outline(img, rect, pad=3):
    """Draw the clicked control's box into the picture."""
    from PIL import ImageDraw
    x0, y0, x1, y1 = rect
    x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
    x1 = min(img.width - 1, x1 + pad)
    y1 = min(img.height - 1, y1 + pad)
    if x1 <= x0 or y1 <= y0:
        return
    d = ImageDraw.Draw(img)
    for i in range(OUTLINE_PX):
        d.rectangle((x0 - i, y0 - i, x1 + i, y1 + i), outline=OUTLINE_RGB)
