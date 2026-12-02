# Installing Crystal Studio

There are two ways to install Crystal Studio: the installer, which sets up everything for you, or [by hand](#installing-manually) with pip.

## Requirements

- macOS or Linux. On Windows, use [WSL](https://learn.microsoft.com/windows/wsl/).
- A pret Gen-2 disassembly that one of the adapters supports. The installer can clone [pokecrystal](https://github.com/pret/pokecrystal) for you.
- To build the ROM: the [RGBDS](https://github.com/gbdev/rgbds) version your disassembly's `INSTALL.md` asks for.
- To boot it: [SameBoy](https://sameboy.github.io). See [how pret-toolkit finds it](https://github.com/ricccec/pret-toolkit/blob/main/docs/library.md#before-you-build-on-it).

The installer only needs `git` and `curl`; it fetches the rest. A manual installation also needs Python 3.11 or newer.

## Using the installer

```bash
curl -sSL https://raw.githubusercontent.com/ricccec/crystal-studio/main/install.sh | sh
```

Everything goes under your home directory, without `sudo`. The installer first tells you what it is about to do and asks you to confirm, then:

1. installs [uv](https://docs.astral.sh/uv/) if you don't have it, which also fetches Python 3.11+ if needed, and adds `~/.local/bin` to your shell's `PATH`;
2. installs Crystal Studio with uv, in its own environment;
3. clones [pokecrystal](https://github.com/pret/pokecrystal) at the commit Crystal Studio is tested against, unless you skip it;
4. downloads the RGBDS version pokecrystal asks for, unless yours already fits;
5. downloads SameBoy on macOS, unless you have it or skip it (on Linux it tells you what to install);
6. offers to open Crystal Studio on the clone, or on a repo you name.

The RGBDS and SameBoy downloads are checked against the SHA-256 GitHub publishes for them. Run the installer again at any time to update Crystal Studio; the other steps are skipped when their result is already there.

To see what it would do first, read it, or run it with `--dry-run`:

```bash
curl -sSL https://raw.githubusercontent.com/ricccec/crystal-studio/main/install.sh | sh -s -- --dry-run
```

Its options:

| Option | What it does |
|---|---|
| `--dry-run` | Shows what would be done, and changes nothing |
| `--yes` | Accepts every default without asking |
| `--no-checkout` | Skips cloning pokecrystal |
| `--no-sameboy` | Skips downloading SameBoy |
| `--open PATH` | At the end, opens Crystal Studio on `PATH` without asking |

Pass them after `sh -s --`, as in the dry-run example.

## Installing manually

Crystal Studio and its dependencies are distributed directly from Git repositories rather than PyPI, so name all three in one command:

```bash
pip install \
    git+https://github.com/ricccec/pret-toolkit \
    git+https://github.com/ricccec/crystal-studio-api \
    git+https://github.com/ricccec/crystal-studio
```

Then install RGBDS and SameBoy yourself:

- **RGBDS:** follow your disassembly's `INSTALL.md` ([pokecrystal's](https://github.com/pret/pokecrystal/blob/master/INSTALL.md)), which names the version it needs and how to get it on each system. RGBDS's own [install guide](https://rgbds.gbdev.io/install) covers the rest.
- **SameBoy:** on macOS, download it from its [downloads page](https://sameboy.github.io/downloads/). On Linux, install it from your distribution's packages if they have it, or [build it from source](https://github.com/LIJI32/SameBoy#compilation).

## Launching

Run Crystal Studio from anywhere inside a disassembly, or point it at one:

```bash
crystal-studio
crystal-studio --root /path/to/pokecrystal
```

The IDE finds the adapter that recognizes the disassembly, and shows only what that adapter supports.
