"""The pokecrystal adapter: vanilla's source dialect.

Vanilla is the family's median: polished and every modern hack write the same
`def_*` event grammar. This package reads a stock pokecrystal checkout into the
records `crystal_studio_sdk.contract` declares, and writes edits back to its source. It
also lints dialogue, and builds the game and boots it on a chosen map.

It measures text in tiles when the checkout has the charmap and engine files
the widths come from. Without them, that capability is absent.
"""
