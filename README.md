# Folder Layouts for Nemo

Makes the [Nemo](https://github.com/linuxmint/nemo) file manager remember its
list-view columns, including their **widths**, and share them between folders of
the same type. Arrange the columns in one music folder and every music folder
follows.

![The Folder Layout menu](docs/menu.png)

## Features

- Remembers which columns are shown, their order and width, the sort order, and
  list, icon or compact view.
- Keeps separate layouts for Music, Videos, Pictures, Documents and General.
- Saves as you rearrange things. There is no save button.
- Works out a folder's type by itself, and lets you override it.
- Runs as an extension. Nemo itself is not modified.

## Install

You need Nemo with `nemo-python`. On Linux Mint:

```sh
sudo apt install nemo-python
```

For columns such as Artist, Album and Length, also install
`nemo-media-columns`. Without it, those columns are skipped.

```sh
git clone https://github.com/badgeruk/nemo-folder-layouts.git
cd nemo-folder-layouts
./install.sh
nemo -q    # closes open Nemo windows; then open Nemo again
```

To remove it, run `./install.sh --uninstall` and restart Nemo.

## How a folder gets its layout

The first match wins:

1. The nearest folder, itself or a parent, that you assigned from the menu.
2. Your Music, Videos, Pictures and Documents folders, and everything in them.
3. Elsewhere, the type that makes up at least 60% of the folder's contents.
4. General.

## The menu

Right-click empty space in a folder and open **Folder Layout**:

| Item | What it does |
| --- | --- |
| Automatic | Removes your assignment and uses the rules above |
| Music, Videos, … | Uses that layout here and in subfolders |
| Own layout | Gives this folder and its subfolders a separate layout |
| Reset | Puts the current layout back to its starting columns |
| Lock all layouts | Stops changes being saved until you unlock |

Settings are stored in `~/.config/nemo-folder-layouts/layouts.json`.

## Limitations

- Icon zoom level is not remembered.
- The Name column still stretches to fill spare space, as usual in Nemo.
- Trash, Recent, Favourites and search results are left alone.
- Folders on network locations are not scanned, so assign those by hand.

## Compatibility

Tested with Nemo 6.0.2. It depends on some of Nemo's internal widget names, so a
future version could break it. If so, please open an issue with the output of
`nemo --version` and any `nemo-folder-layouts` errors shown when you run `nemo`
from a terminal.

## Licence

[MIT](LICENSE)
