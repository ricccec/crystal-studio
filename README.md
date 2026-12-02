# Crystal Studio

**A plugin-based terminal IDE for Pokémon Gen-2 ROM hacking.**

Crystal Studio brings a unified development environment to [pret](https://github.com/pret) Game Boy Gen-2 disassemblies. Browse maps, place NPCs and warps, run validation, and boot your game in an emulator — without manually navigating assembly files.

![Crystal Studio main interface](docs/images/crystal-studio.png)

## Features

- **Map editing** — Browse maps, edit their headers and connections, and create new ones.
- **Entity editing** — Add, edit and delete NPCs, trainers, warps, triggers, and game objects.
- **Dialogue** — Reword a map's text, with a ruler that shows whether each line fits its text box.
- **Validation** — Lint the whole repo, mainly for dialogue that overflows its box, and check again after every edit.
- **Build and boot** — Build the ROM and boot it in SameBoy, standing on the map and at the position you picked.
- **Plugin architecture** — Extend the IDE to support your own ROM hack without modifying Crystal Studio itself.

| Edit an NPC | Preview every change as a diff |
|:---:|:---:|
| <a href="docs/images/edit-npc.png"><img src="docs/images/edit-npc.png" alt="Editing an NPC" width="400"></a> | <a href="docs/images/diff-preview.png"><img src="docs/images/diff-preview.png" alt="A change previewed as a diff" width="400"></a> |
| **Discover bugs and issues with the bundled linter** | **Edit a trainer** |
| <a href="docs/images/findings.png"><img src="docs/images/findings.png" alt="The findings list" width="400"></a> | <a href="docs/images/edit-trainer.png"><img src="docs/images/edit-trainer.png" alt="Editing a trainer" width="400"></a> |

## Designed around plugins, not ROM hacks

Crystal Studio is built around a simple architectural principle: **the IDE should not need to know which ROM hack it is editing.**

Instead of hardcoding game-specific behavior, Crystal Studio delegates it to plugins through a shared interface. Each plugin provides an adapter that recognizes a compatible disassembly and declares the capabilities it supports. The IDE uses those capabilities to determine which operations and interfaces are available. If an adapter does not implement a capability, the corresponding functionality simply isn't exposed.

```text
                         Crystal Studio
                            (the IDE)
                                │
                                ▼
                       crystal-studio-api
                                ▲
        ┌───────────────┬───────┴───────┬───────────────┐
        │               │               │               │
     vanilla        polished           ...        your adapter
  (pokecrystal)    (Polished)
```

### Supported disassemblies

The following adapters are currently available:

| Disassembly | Adapter |
|---|---|
| [pokecrystal](https://github.com/pret/pokecrystal) | Bundled |
| [Polished Crystal](https://github.com/Rangi42/polishedcrystal) | Bundled |
| [Pokémon Prism](https://github.com/ricccec/pokeprism) | [pokeprism-devtools](https://github.com/ricccec/pokeprism-devtools) |

To add support for another disassembly, write an adapter with the [crystal-studio-api](https://github.com/ricccec/crystal-studio-api) package. Crystal Studio itself doesn't change.

## AI disclosure

Crystal Studio was developed with substantial assistance from AI coding agents, with humans leading the ideas, architecture, design decisions, testing, and debugging.

We say this openly because AI assistance fundamentally shaped how the project was built. If you're not comfortable using AI-developed software, Crystal Studio might not be for you.

## Getting started

Install Crystal Studio and everything it needs with one command, on macOS or Linux:

```bash
curl -sSL https://raw.githubusercontent.com/ricccec/crystal-studio/main/install.sh | sh
```

[docs/installation.md](docs/installation.md) explains what it does, its options, and how to [install manually](docs/installation.md#installing-manually) with pip instead.

## Project status

Crystal Studio is under active development.

The plugin architecture is designed to support additional Gen-2 disassemblies without requiring changes to the core IDE. Contributions, [bug reports](https://github.com/ricccec/crystal-studio/issues), and third-party adapters are welcome. To work on Crystal Studio's own source, see [CONTRIBUTING.md](CONTRIBUTING.md).

## Disclaimer

Crystal Studio is an independent fan-made project. It is not affiliated with or endorsed by Nintendo, Game Freak, Creatures, or The Pokémon Company.

Pokémon is a trademark of Nintendo.

## License

[MIT](LICENSE)