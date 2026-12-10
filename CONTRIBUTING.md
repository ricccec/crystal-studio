# Contributing to Crystal Studio

This page is for working on Crystal Studio's own source. To make the IDE
support another disassembly, you don't need to change anything in this repo: just write an adapter
with [crystal-studio-api](https://github.com/ricccec/crystal-studio-api).

Bug reports go to the [issue tracker](https://github.com/ricccec/crystal-studio/issues).

## Setting up

Clone the repository and install it in editable mode, with the static-check
tools. Name `pret-toolkit` and `crystal-studio-api` by URL,
because neither is on PyPI:

```bash
git clone https://github.com/ricccec/crystal-studio
cd crystal-studio
python3 -m venv .venv && . .venv/bin/activate
pip install git+https://github.com/ricccec/pret-toolkit \
            git+https://github.com/ricccec/crystal-studio-api \
            -e '.[checks]'
```

> Name them in the same `pip install` as `-e '.[checks]'`: pip resolves the
> bare dependency names only against URLs given in the same command.

Building and booting a ROM also needs RGBDS and SameBoy; see
[docs/installation.md](docs/installation.md#installing-manually).

## Project structure

The distribution ships two Python packages:

- `crystal_studio` is the IDE.
- `crystal_studio_hacks` holds the two bundled adapters, `vanilla` (pokecrystal)
  and `polished` (Polished Crystal), and the new-map code they share.

It depends on:

- [pret-toolkit](https://github.com/ricccec/pret-toolkit): disassembly tooling.
- [crystal-studio-api](https://github.com/ricccec/crystal-studio-api): the plugin contract.
- [Textual](https://github.com/Textualize/textual): the terminal UI framework.
- [Rich](https://github.com/Textualize/rich): terminal rendering.

The IDE never imports an adapter, and no adapter imports the IDE: both meet only
at crystal-studio-api. [pokeprism-devtools](https://github.com/ricccec/pokeprism-devtools)
is a separate package for that reason, and neither project depends on the other.

## Running the tests

The suite runs on [`pret-test`](https://github.com/ricccec/pret-toolkit/blob/main/docs/pret-test.md),
which comes bundled with pret-toolkit:

```bash
pret-test               # pyflakes, then the tests, against the pinned trees
pret-test --checks      # only the static checks
pret-test --worktree    # the tests against your own checkouts, edits and all
```

Some tests read real disassemblies, to check the adapters against an actual
tree. `pret-test` fetches a clean copy of each, at the commit pinned in
`pyproject.toml` under `[tool.pret-test.upstreams]`:

| Repository | Pinned commit |
|---|---|
| [pret/pokecrystal](https://github.com/pret/pokecrystal) | `31880ea` |
| [Rangi42/polishedcrystal](https://github.com/Rangi42/polishedcrystal) | `a79dd2a` |

Test cases that need a built ROM skip until you run `make` in the pinned copy;
`pret-test --fetch` prints where it is.

## Before you open a pull request

- `pret-test` passes, with no new skips you can't explain.
- A change to how the IDE calls an adapter is checked against
  [pokeprism-devtools](https://github.com/ricccec/pokeprism-devtools) too.
