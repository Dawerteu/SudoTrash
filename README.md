# SudoTrash

SudoTrash is a small tray utility with a floating drop zone. Drop files or folders into the bin, keep them in a persistent queue, then delete the whole queue with `sudo rm -rf` when you are ready. It can also empty `~/.local/share/Trash`, install a desktop launcher, and enable autostart.

## Features

- tray icon with a floating drag-and-drop bin window
- persistent queue stored in `~/.local/state/sudotrash/state.json`
- delete queued paths through a terminal with `sudo`
- empty the user trash folder
- tray-controlled bin window that stays hidden until you open it from the tray
- desktop launcher install/remove and autostart actions from the tray menu

## Run

```bash
chmod +x setup-deps.sh run.sh
./setup-deps.sh
./run.sh
```

## Notes

- deleting protected files still requires a working `sudo`
- supported terminal emulators: `kitty`, `wezterm`, `alacritty`, `konsole`, `xfce4-terminal`, `gnome-terminal`, `xterm`
