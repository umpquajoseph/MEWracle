# MEWracle

**Open-source software for designing melt electrowriting (MEW) scaffolds and modeling how they print, on any MEW printer.**

Design a scaffold and MEWracle writes its G-code, then shows you where every fiber will land: how far the jet trails the nozzle, how much each fiber sags between crossings, and how far it fuses into the layer below.

**[Download for Windows](https://github.com/umpquajoseph/MEWracle/releases)** · [Get started](#get-started) · [Work with an AI agent](#work-with-an-ai-agent)

![MEWracle at work: a scaffold designed, regenerated as a circle and moved, then printed fiber by fiber in the simulated printer](assets/readme/demo.gif)

## From design to print

The app's top row is the workflow, left to right.

1. **Setup.** Describe your printer once: the collector, where G-code zero is, your firmware, and your process settings. Save it as a preset.
2. **Calibrate.** Print, measure, and fit the model to your printer and polymer. Optional at first.
3. **Design.** Build the scaffold and press Generate.
4. **Simulation.** Watch the printhead lay every fiber in 3-D.
5. **Save or send.** Save the G-code, or send it to the printer over the network.

## Design a scaffold

Set the footprint, fiber spacing, layer count and layer angles, and the 3-D preview redraws with each change. Generate writes the G-code.

![The Design page: a ten-layer scaffold drawn as 3-D fibers, with looped turns around its edges](assets/readme/design-tubes.webp)

- **Footprints.** Draw your own convex outline, or start from a rectangle, circle, ellipse or polygon.
- **Patterns.** Grade the pore size across a layer, or make the fibers wave.
- **Layouts.** Tile a scaffold into an array, put several in one print side by side or stacked, or add a small stabilization scaffold so the jet settles before yours starts.
- **Tubes.** Switch the collector to a rotating mandrel and set the winding angle, pore size, length and layers. MEWracle writes the 4-axis G-code.
- **Fiber target.** Type the fiber diameter you want, and MEWracle finds the pressure, speed or temperature that makes it, and marks what your printer cannot reach.
- **G-code editing.** Edit any line, in MEWracle's output or a file you already have. Insert a dwell, a temperature or a pressure change, stitch in another file, and keep commands you reuse in My library. Compare shows every difference from the plain design and what made it.

## See how it prints

MEW fibers land outside their commanded path due to physics phenomena such as jet lag, fiber fusion, fiber sagging and coiling. Turn on the G-code path to see path and fiber together, or color each fiber by how far it lands from its path.

![The G-code path in yellow over the modeled fibers in blue: the fibers land inside every turn of the path and dip between crossings](assets/readme/path-vs-fiber.webp)

Play the print back and scrub to any moment. The jet lays every fiber in order, on a flat collector or a turning mandrel, with your printer drawn around it.

![Simulation of two tubes on one mandrel, each wound at its own angle, with the jet laying the second](assets/readme/sim-mandrel.webp)

![Simulation of a scaffold of looping fibers, seen through the printhead of the MEWron 0.2](assets/readme/sim-plate.webp)

*Top: two tubes on one mandrel, each wound at its own angle. Bottom: looping fibers, seen through the printhead of the MEWron 0.2.*

## Tune it to your printer

MEWracle starts with values measured on the developers' printer. Until you calibrate it on yours, treat every diameter, lag and sag it shows as an example, not a prediction for your machine.

The Calibrate page has a procedure for each effect the model predicts. Each one tells you what to print and what to measure, then fits the model to your measurements. Critical translation speed (CTS) and jet lag can be calibrated on a mandrel as well as a plate.

After a print, lay a micrograph of the real scaffold over the model to see how closely they match.

<details>
<summary><b>Physics simulated</b></summary>

| Effect | Depends on |
|---|---|
| Fiber diameter | Pressure, needle, melt viscosity and print speed |
| Melt viscosity | Temperature |
| CTS | User-set, not predicted |
| Jet lag | Print speed relative to CTS, and nozzle height |
| Sagging | The gap between the fibers that hold a fiber up |
| Fusion | Fiber diameter |

</details>

## Print and export

- **Firmware.** MEWracle writes G-code in Klipper, RepRapFirmware (Duet), Marlin, GRBL or Aerotech syntax, or a flavor you define.
- **Printer link.** Send the job over the network to a Klipper printer running Moonraker, then watch it move, set temperatures and jog from MEWracle.
- **STL.** Export the modeled fibers for meshing and simulation: the whole print, or a few pores cut out with a box, circle, sphere or outline.
- **Presets.** Save a design, a printer setup or your physics values, and share it with a colleague.

## Keep a lab record

Print History records every Generate. Reproduce an old run, compare two side by side, add notes, or graph one setting across runs. Export a run as a CSV, or as a PDF with a picture of the fibers, for your lab notebook.

## Work with an AI agent

MEWracle has an MCP server. MCP is the open standard AI agents use to work inside other software. Claude Desktop, Claude Code, Cursor, VS Code and any other MCP client can connect.

A connected agent works in MEWracle as you do. It reads the screen, changes settings, presses buttons and looks at the 3-D views. By default it works in the window you have open, so you see every change. With the argument `--hidden`, it gets a MEWracle of its own instead, with no window.

![Three tubes on one 4 mm mandrel, each wound in its own pattern: an auxetic re-entrant honeycomb, chevron rings with a wave in them, and a diamond helix](assets/readme/ai-scaffold.webp)

*Three tubes on one 4 mm mandrel, designed by Claude Code through MEWracle's MCP server.*

An agent can:

- Teach you the software, pointing at each control on screen and following what you do.
- Find the tools you need when you describe what you want to make.
- Design a scaffold from your prompt, generate the G-code and check it in the Simulation.
- Change MEWracle itself, if you run it from the source: edit the code, restart with your work kept, and test the change.

To connect it:

- Ask your agent of choice to set it up for you, and give it the link to this page.
- Or add a local server in your agent's MCP settings. Its command is the path to `MEWracle.exe`, and its argument is `mcp`.

## Get started

**Download the app (Windows)**

1. Download the newest zip from [Releases](https://github.com/umpquajoseph/MEWracle/releases).
2. Unzip it.
3. Double-click `MEWracle.exe` in the unzipped folder.
4. Optional: to see the whole MEWron 0.2 printer, not just its printhead, copy this repository's `machine_models` folder next to `MEWracle.exe`.

**Or get the source (Windows)**

1. `git clone https://github.com/umpquajoseph/MEWracle`
2. Double-click `Setup.bat` and press Install.
3. Open MEWracle from the new desktop shortcut.

The Home page starts a new design, opens a saved one or a G-code file, and shows your recent work and the example designs as pictures. Open an example to see what MEWracle can do. Under Help, *Build a first scaffold* takes you through your first design, and *Tour of the window* walks along the top row, from Setup to Simulation.

## Build on it

MEWracle is open source. Every model above is in the code, to read, question and replace. A new scaffold pattern, a better physical model or support for another printer can go in for everyone who uses it.

- **License.** GNU AGPL-3.0, see [LICENSE](LICENSE). Copyright and third-party notices are in [NOTICE](NOTICE).
- **Cite.** If MEWracle helps your research, please cite it using [CITATION.cff](CITATION.cff). A paper describing it is in preparation.
- **Bugs and questions.** Open an issue on [GitHub Issues](https://github.com/umpquajoseph/MEWracle/issues).
