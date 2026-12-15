# Death Cargo Fixes

A Windows executable patcher for the build of **Death Cargo** commonly distributed as `Death.Argo.rar`. The patcher creates `DeathCargo-Direct.exe` alongside your original executable and uses the assets already in your game folder.

## Supported build

The patcher checks the SHA-256 of `DeathCargo.exe` before writing anything. It supports this exact executable:

```text
568fa47825ccc813df8a28b34aa667457744dbd7d030fc8bfba311a5b86d2165
```

The archive name is a useful clue. The executable hash determines compatibility. To check your copy in PowerShell, run `Get-FileHash .\DeathCargo.exe`.

## Installation

1. Install Python 3 on Windows if needed. The patcher uses only the Python standard library.
2. Put [`patch_deathcargo.py`](patch_deathcargo.py) in your extracted game folder alongside `DeathCargo.exe`.
3. Open PowerShell in that folder and run:

   ```powershell
   python .\patch_deathcargo.py
   ```

4. Launch `DeathCargo-Direct.exe` from the game folder. Close it before rerunning the patcher with different options.

## What the patch changes

- Goes straight to the title screen. The original activation sequence used local marker files and chose among four activation paths. The patch removes the need for codes, dummy files, and Recycle Bin steps.
- Runs the launcher and its embedded runtime with normal user permissions. Disables the menu actions that could delete nearby Death Cargo executables.
- Adds D-pad movement, including diagonals, alongside analog stick movement. Start confirms menu selections and pauses active matches. Select returns to the main menu from a paused match and quits from the title screen.
- Lets keyboard bindings and gamepad input work together. Menu arrows and Enter work independently of the selected preset and connected gamepads. Escape backs out of supported menu screens, including Options and both players’ Controls pages. Character selection uses the assigned player controls.
- Adds Alt+Enter to toggle fullscreen and windowed mode. Enables the windowed title-bar buttons and uses standard Windows maximize behavior. Dragging or maximizing a window uses the game’s existing scaling behavior.

## Keyboard presets

| Action | Set 1 | Set 2 | Set 3 |
| --- | --- | --- | --- |
| Jump | W | F | Up arrow |
| Left | A | Z | Left arrow |
| Right | D | C | Right arrow |
| Down | S | X | Down arrow |
| Fast | H | N | Numpad 7 |
| Lunge | J | M | Numpad 8 |
| Strong | K | `,` | Numpad 9 |
| T.W. | Space Bar | `.` | Numpad 4 |

## Patcher options

All fixes are enabled by default. Flags apply when you generate the executable.

| Flag | Effect |
| --- | --- |
| `--no-gamepad` | Use the original gamepad behavior. |
| `--no-keyboard` | Keep the original keyboard presets, labels, and device polling. |
| `--no-menu-keys` | Disable the added arrow, Enter, and Escape menu shortcuts. |
| `--no-alt-enter` | Disable the fullscreen shortcut. |
| `--no-window-fixes` | Keep the original title-bar button and close behavior. |
| `--start-button N` | Set the Windows joystick button number for Start. Defaults to 8. |
| `--select-button N` | Set the Windows joystick button number for Select. Defaults to 7. |

Button numbers are 1–32 and may vary by controller or driver. Assign distinct numbers to Start and Select. Use `--help` to list the available flags.

```powershell
python .\patch_deathcargo.py --start-button 10 --select-button 9
```

## Game files

Bring your own copy of the supported build. The Python patcher requires the original executable and the game’s asset folders. The original executable stays in place when you run the patcher.
