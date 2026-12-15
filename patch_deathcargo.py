"""Build a separate direct-to-menu EXE from the original Death Cargo release."""
from pathlib import Path
import hashlib
import struct
import zlib
import argparse
import atexit
import os
import sys

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--no-pause", action="store_true", help="Exit immediately without waiting for a key.")
parser.add_argument("--no-gamepad-remap", action="store_true",
                    help="Keep the original face-button order while applying the other gamepad fixes.")
parser.add_argument("--no-alt-enter", action="store_true", help="Disable the Alt+Enter fullscreen shortcut.")
parser.add_argument("--no-window-fixes", action="store_true", help="Keep original close and title-bar button behavior.")
parser.add_argument("--no-menu-keys", action="store_true",
                    help="Disable fixed menu arrows, Enter, Escape, and Select-as-Escape at character select.")
parser.add_argument("--no-keyboard", action="store_true",
                    help="Keep the original keyboard sets, labels and input behavior.")
parser.add_argument("--no-gamepad", action="store_true",
                    help="Keep the original controls without D-pad, Start or Select changes.")
parser.add_argument("--start-button", type=int, choices=range(1, 33), metavar="N",
                    help="Confirm menu selections and pause active matches (1-32, default 8).")
parser.add_argument("--select-button", type=int, choices=range(1, 33), metavar="N",
                    help="Use Escape at character select, return from pause, or quit (1-32, default 7).")
args = parser.parse_args()

def wait_before_exit():
    if not sys.stdin.isatty():
        return
    if os.name == "nt":
        import msvcrt
        print("\nPress any key to exit . . .", end="", flush=True)
        msvcrt.getwch()
        print()
    else:
        input("\nPress Enter to exit . . .")

if not args.no_pause:
    atexit.register(wait_before_exit)
if args.no_gamepad and (args.start_button or args.select_button):
    parser.error("--no-gamepad cannot be combined with button assignments")
args.start_button = args.start_button or 8
args.select_button = args.select_button or 7
if args.start_button == args.select_button:
    parser.error("Assign different numbers to --start-button and --select-button")

root = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
source = root / "DeathCargo.exe"
target = root / "DeathCargo-Direct.exe"
try:
    data = source.read_bytes()
except OSError as error:
    raise SystemExit(f"Could not read {source}: {error.strerror}") from error
if hashlib.sha256(data).hexdigest() != "568fa47825ccc813df8a28b34aa667457744dbd7d030fc8bfba311a5b86d2165":
    raise SystemExit("Unrecognized DeathCargo.exe. No changes made.")

# Fusion 2 build 255, Logo frame, compressed event list (0x333D).
offset = 1645730 + 8 + 1030
tag, flags, size, raw_size, packed_size = struct.unpack_from("<HHIII", data, offset)
assert (tag, flags, size, raw_size, packed_size) == (0x333D, 1, 2950, 22002, 2942)
start = offset + 16
end = start + packed_size
events = zlib.decompress(data[start:end])
# Reuse Start of Frame and the game's successful Next Frame action.
condition = events[76:92]
action = events[17882:17896]
assert struct.unpack_from("<Hhh", condition) == (16, -3, -1)
assert struct.unpack_from("<Hhh", action) == (14, -3, 0)
group = struct.pack("<hBB", -44, 1, 1) + events[66:76] + condition + action
header = bytearray(events[:62])
for position in (50, 58):  # ERes and ERev
    struct.pack_into("<I", header, position, len(group))
replacement = header + group + b"<<ER"
packed = zlib.compress(replacement, 9)
assert len(packed) <= packed_size
# Retain the outer chunk allocation so every subsequent offset stays fixed.
result = data[:start-8] + struct.pack("<II", len(replacement), len(packed))
result += packed.ljust(packed_size, b"\0") + data[end:]

# The menu tries to delete five EXE names, including the original.
# Use Fusion's system no-op, retaining event lengths and group offsets.
menu_start = 1649779 + 8 + 1206 + 16
menu_end = menu_start + 31730
menu = bytearray(zlib.decompress(data[menu_start:menu_end]))
for pos in (27226, 27426, 27626, 27838, 28046):
    stop = pos - struct.unpack_from("<h", menu, pos)[0]
    act = pos + 14
    for _ in range(menu[pos+2]):
        act += struct.unpack_from("<H", menu, act)[0]
    length = stop - act
    assert struct.unpack_from("<Hhh", menu, act) == (length, 35, 85)
    assert b".exe" in menu[act:stop]
    menu[act:stop] = struct.pack("<Hhh", length, -1, 0).ljust(length, b"\0")
compressed = zlib.compress(menu, 9)
assert len(compressed) <= menu_end - menu_start
result = (result[:menu_start-4] + struct.pack("<I", len(compressed))
          + compressed.ljust(menu_end-menu_start, b"\0") + result[menu_end:])
assert zlib.decompress(result[menu_start:menu_end]) == menu
# Fusion's 0x2242 checksum covers chunks starting at 0x222F.
def checksum(blob, start=1624160):
    block = blob[start:1811747]
    whole = len(block) & ~3
    value = 0
    for word, in struct.iter_unpack("<I", block[:whole]):
        value = ((value << 1) + (value >> 31) + word) & 0xffffffff
    for byte in block[whole:]:
        value = ((value << 1) + (value >> 31) + byte) & 0xffffffff
    return value ^ 13

assert checksum(data) == struct.unpack_from("<I", data, 1811755)[0]
result = result[:1811755] + struct.pack("<I", checksum(result)) + result[1811759:]
assert len(result) == len(data) and zlib.decompress(result[start:end]) == replacement
# Both the launcher and its compressed stdrt.exe request elevation.
# Keep XML resource lengths and Fusion package offsets unchanged.
def standard_user(image):
    old = b'level="requireAdministrator"'
    if image.count(old) != 1:
        raise SystemExit("Unexpected execution-level manifest.")
    return image.replace(old, b'level="asInvoker"'.ljust(len(old)))

previous = result
runtime_start = 364595
capacity = struct.unpack_from("<I", result, runtime_start - 4)[0]
runtime_end = runtime_start + capacity
base_runtime = standard_user(zlib.decompress(result[runtime_start:runtime_end]))

def controller_runtime(button, select=None):
    """Patch the fixed-base x86 Fusion runtime, using existing section padding."""
    image = bytearray(base_runtime)

    def hook(site, original, dest, body):
        old = bytes.fromhex(original)
        code = bytes.fromhex(body)
        assert image[site:site+len(old)] == old
        assert not any(image[dest:dest+len(code)])
        image[site:site+len(old)] = (b"\xe9" + struct.pack("<i", dest-site-5)).ljust(len(old), b"\x90")
        image[dest:dest+len(code)] = code

    # Include the new routines and per-device state in .text and .data.
    assert struct.unpack_from("<I", image, 0x1f8)[0] == 0x4f825
    assert struct.unpack_from("<I", image, 0x248)[0] == 0x381c
    struct.pack_into("<I", image, 0x1f8, 0x4f920 if select is None else 0x4f9a0)
    struct.pack_into("<I", image, 0x248, 0x38a0)

    # Clear both press flags before polling. The Start-only variant is
    # retained solely to recognize and upgrade the previous patch.
    hook(0x1f590, "83ec3c5556", 0x50830,
         "c6052078450000 83ec3c5556 e954edfcff" if select is None else
         "66c705207845000000 83ec3c5556 e952edfcff")
    # JOYINFOEX: request POV and continuous POV in addition to X/Y/buttons.
    # Initialize the hat to centered for drivers that leave it untouched.
    hook(0x1f635, "c744242483000000", 0x50850,
         "c7442424c3020000 c7442448ffff0000 e9d8edfcff")
    # After the original analog calculation, record a rising button edge
    # per joystick (ESI = device * 32). Centered POV keeps the stick.
    # Otherwise round hundredths of degrees to the nearest octant.
    hook(0x1f6ac, "8b4c2438c1e1040bd9", 0x50870,
         f"8b4c2438 0fbae1{button-1:02x} 0f92c0 3a8630784500 888630784500 "
         "7607 c6052078450001 8b442440 3da08c0000 7318 05ca080000 "
         "31d2 bf94110000 f7f7 83e007 0fb698d0084500 c1e104 09cb e9f8edfcff")
    image[0x508d0:0x508d8] = bytes([1, 9, 8, 10, 2, 6, 4, 5])
    # Only the match pause condition has Escape, 5 conditions, 11 actions
    # and global 25 == 3. Keep the original guards and key repeat logic.
    # Start never sends an Escape key or satisfies the paused-state exit event.
    hook(0x7aca, "6683b834040000027520", 0x508e0,
         "66837e141b 7523 803d2078450001 751a 66817ef4050b 7512 "
         "66837e2c19 750b 837e3e03 7505 e9fc71fbff "
         "6683b83404000002 0f85dc71fbff e9b771fbff")
    if select is not None:
        # After direction processing, test Select in the original button
        # mask. Each joystick keeps its own previous state across frames.
        hook(0x508b8, "e9f8edfcff", 0x50920,
             f"0fba642438{select-1:02x} 0f92c0 3a8631784500 888631784500 "
             "7607 c6052178450001 e972edfcff")
        # Inspect Select before falling through to the Start/keyboard path.
        # Require a fresh Select without Start. Match only paused return
        # (3 conditions, 58 actions, global 25 == 9) or main quit
        # (2 conditions, 4 actions, object 8 value == 0). Consume the
        # edge so a transition cannot turn a single press into two exits.
        image[0x7aca:0x7acf] = b"\xe9" + struct.pack("<i", 0x50950 - 0x7acf)
        code = bytes.fromhex(
            "66837e141b 7543 66813d207845000001 7538 66817ef4033a 750f "
            "66837e2c19 7529 837e3e09 7523 eb15 66817ef40204 7519 "
            "66837e1e08 7512 837e3e00 750c c6052178450000 e96c71fbff e941ffffff")
        assert not any(image[0x50950:0x50950+len(code)])
        image[0x50950:0x50950+len(code)] = code
    return bytes(image)

# Fusion's internal order is up/down/left/right, strong/fast/T.W./lunge.
# These are virtual keys, including VK_OEM_COMMA and VK_OEM_PERIOD.
PRESETS = (
    (87, 83, 65, 68, ord("K"), ord("H"), 32, ord("J")),
    (70, 88, 90, 67, 188, 78, 190, 77),
    (38, 40, 37, 39, 105, 103, 100, 104),
)

def keyboard_runtime(runtime, legacy=False):
    # Merge the live bindings into each player slot after polling the pad,
    # including a failed poll. Keyboard-only slots are already populated.
    # Keep the old inline shortcuts only for recognizing prior builds.
    image = bytearray(runtime)
    assert image[0x1f6bb:0x1f6c3] == bytes.fromhex("8b5424148b4c2410")
    assert not any(image[0x509b0:0x50a98])
    struct.pack_into("<I", image, 0x1f8, 0x4fad0)
    image[0x1f6bb:0x1f6c3] = b"\xe9" + struct.pack("<i", 0x509b0-0x1f6c0) + b"\x90"*3
    code = bytes.fromhex(
        # Players 1 and 2, live key table at app->controls + 8.
        "83fd20737fa1bc7545008bb0540200008b54241431db66833c1605740e"
        "8d742e16bf08000000e866000000"
        # Menu frame (1), Player 1 aliases.
        "85ed753fa1bc75450083b8f00100000175316a0dff15f01645006685c0790380cb20"
        "a1bc7545008bb05402000066837e1826740fbe960a4500bf04000000e823000000"
        # Merge and return to Fusion's player loop.
        "8b542410f6c30374038022fcf6c30c74038022f3081a8b5424148b4c2410e982ecfcff"
        # Read EDI keys backwards from ESI with the same GetAsyncKeyState
        # function as the original keyboard branch.
        "31c05331db0fb70650ff15f01645006601db6685c079014383ee024f75e75809c3c3")
    image[0x509b0:0x509b0+len(code)] = code
    struct.pack_into("<4H", image, 0x50a90, *PRESETS[2][:4])
    # In menus accept a tap reported between polls as well as a held key.
    # Route both Fusion's original keyboard poll and the added polls here.
    read_key = bytes.fromhex("ff742404 ff15f0164500 8b0dbc754500 83b9f001000001 "
                             "7509 a801 7405 0d00800000 c20400")
    image[0x50aa0:0x50aa0+len(read_key)] = read_key
    call = bytes.fromhex("ff15f0164500")
    for site in (0x1f605, image.index(call,0x509b0), image.rindex(call,0x509b0,0x50a90)):
        assert image[site:site+6] == call
        image[site:site+6] = b"\xe8" + struct.pack("<i",0x50aa0-site-5) + b"\x90"
    if not legacy:
        image[0x509db:0x50a1e] = b"\xeb\x41" + b"\x90"*65
    return bytes(image)

def menu_runtime(runtime, *, keys=True, start=False):
    """Enable independent P1 navigation only in the menus and Extras."""
    image = bytearray(runtime)
    assert not any(image[0x50b00:0x50c45])
    assert not any(image[0x57822:0x57823])
    struct.pack_into("<I", image, 0x1f8, 0x4fc50)
    struct.pack_into("<I", image, 0x248, 0x38a0)

    def routine(address, code):
        block = bytes.fromhex(code)
        image[address:address+len(block)] = block

    def redirect(site, original, dest, opcode=0xe9):
        old = bytes.fromhex(original)
        assert image[site:site+len(old)] == old
        image[site:site+len(old)] = struct.pack("<Bi",opcode,dest-site-5).ljust(len(old),b"\x90")

    # Character select shares frame 1 with the main menu. Observe Fusion's
    # Set Alterable Value A on object 7, where 666 means fighter selection.
    # This also catches direct returns to select and the switch to stage 707.
    redirect(0x47c57,"5689b104040000",0x50b00)
    routine(0x50b00,
        "5689b104040000 817e0202001f00 7530 66837e0607 7529 66833e2c 7523 "
        "66837e1200 751c a1bc754500 83b8f001000001 750e 817e249a020000 "
        "0f940522784500 e91971ffff")
    # Active for Extras (3) or Menu (1) outside character select.
    routine(0x50b50,
        "8b0dbc754500 83b9f001000003 7412 83b9f001000001 750f "
        "803d2278450000 7506 b801000000 c3 31c0 c3")

    # Reserve the arrows for one navigation cursor. Don't let a preset
    # consume a short tap or move both Controls columns on the same press.
    if keys:
        shared = image[0x1f6bb] == 0xe9
        routine(0x50b90,
            "8b442404 83e825 83f803 770e e8afffffff 85c0 7405 31c0 c20400 "
            + ("e9f1feffff" if shared else "ff25f0164500"))
        if shared:
            for site in (0x1f605,0x50a4a):
                redirect(site,struct.pack("<Bi",0xe8,0x50aa0-site-5).hex(),0x50b90,0xe8)
        else:
            redirect(0x1f605,"ff15f0164500",0x50b90,0xe8)

    # After the focused input loop, poll the five fixed keys independently
    # of selected devices. Map Enter to confirm and prioritize each pressed
    # axis over joystick drift, retaining all other physical input.
    # Move the final JL, preserving the unfocused return at 0x1f6dd.
    redirect(0x1f6d5,"0f8cebfeffff",0x50bba)
    image[0x50bba:0x50bc0] = b"\x0f\x8c" + struct.pack("<i",0x1f5c6-0x50bc0)
    body = bytearray.fromhex("31db")
    if keys:
        body += bytes.fromhex(
            "bf05000000 0fb6873f0c4500 50 ff15f0164500 "
            "01db 66a90180 7401 43 4f 75e6 f6c310 7403 80f330")
        image[0x50c40:0x50c45] = bytes((38,40,37,39,13))
    if start:
        # Either pad's configured Start edge adds the same confirm bit as
        # Enter. Holding Start cannot confirm again on the next screen.
        body += bytes.fromhex("803d2078450001 7503 80cb20")
    body += bytes.fromhex(
        "8b15c4754500 f6c303 7404 80622cfc f6c30c 7404 80622cf3 085a2c")
    assert len(body) < 120
    routine(0x50bc0, f"e88bffffff 85c0 74{len(body):02x} {body.hex()} 5f5b5e5d83c43cc3")
    return bytes(image)

BORDERLESS_CODE = bytes.fromhex(
    "5356578b1d9875450085db0f84a2000000833da078450000755668a478450053"
    "ff150817450085c00f84850000006af053ff152017450085c07478a3a0784500"
    "25ffff307f0d00000080506af053ff15f41745006a00ff151017450089c66a01"
    "ff15101745006a3450566a006a00eb3aff35a07845006af053ff15f4174500"
    "c705a0784500000000008b35a47845008b3da8784500a1ac78450029f08b15"
    "b078450029fa6a34525057566a0053ff152c1745005f5e5bc3")

def window_runtime(runtime, toggle, buttons, toggle_revision=4):
    image = bytearray(runtime)
    if buttons:
        # Allow SC_CLOSE to post Quit and use WS_OVERLAPPEDWINDOW.
        assert image[0x42b62:0x42b64] == bytes.fromhex("7513")
        image[0x42b62:0x42b64] = b"\x90\x90"
        image[0x32874:0x3287b] = bytes.fromhex("b90000cf00 eb22")
        struct.pack_into("<I",image,0x1f8,0x4fda0)
        # Let Windows calculate the maximized work area in windowed mode.
        image[0x42287:0x4228d] = struct.pack("<BiB",0xe9,0x50d80-0x4228c,0x90)
        image[0x50d80:0x50d98] = bytes.fromhex(
            "833dd075450000 0f848c1fffff 8b0d78754500 e9f514ffff")
        image[0x41c7a:0x41c7f] = struct.pack("<Bi",0xe9,0x50d20-0x41c7f)
        # Close via the message loop. Maximize via ShowWindow so it
        # stays an ordinary Windows window.
        code = bytes.fromhex(
            "83fb10 742e 81fb12010000 7533 89f8 25f0ff0000 3d60f00000 7418 "
            "3d30f00000 751e 6a03 ff742478 ff155c174500 e92815ffff "
            "6a00 ff15ac184500 e91b15ffff a1c4754500 e9150fffff")
        image[0x50d20:0x50d20+len(code)] = code
    if toggle:
        assert not any(image[0x50c50:0x50d10])
        struct.pack_into("<I",image,0x1f8,0x4fda0 if buttons else 0x4fd10)
        struct.pack_into("<I",image,0x248,0x38a0)
        # WM_SYSKEYDOWN, VK_RETURN, Alt context, first press only. Use
        # Fusion's own switch-to-fullscreen and restore-window routines.
        if buttons:
            assert image[0x50d5b] == 0xe9
            struct.pack_into("<i",image,0x50d5c,0x50c50-0x50d60)
        else:
            assert image[0x41c7a:0x41c7f] == bytes.fromhex("a1c4754500")
            image[0x41c7a:0x41c7f] = struct.pack("<Bi",0xe9,0x50c50-0x41c7f)
        code = bytes.fromhex(
            "81fb04010000 7549 83ff0d 7544 8b842480000000 a900000020 7436 "
            "a900000040 752a 833dbc75450000 7426 c6052378450001 "
            "833dd075450000 750c 6a00 e8cedffeff 83c404 eb05 e8f4e5feff "
            "e9da15ffff a1c4754500 e9d40fffff")
        if toggle_revision >= 2:
            # Share the toggle between the window message and the menu key
            # poll. The latch prevents both paths toggling on one press.
            struct.pack_into("<I",image,0x1f8,0x4fe70)
            assert not any(image[0x50da0:0x50e70])
            code = bytes.fromhex(
                "83ff0d 753e 81fb05010000 742f 81fb01010000 7427 81fb04010000 7526 "
                "8b842480000000 a900000020 7418 a900000040 7505 e8a9010000 "
                "e9ef15ffff c6052378450000 a1c4754500 e9e20fffff")
            helper = bytes.fromhex(
                "833dbc75450000 7431 803d2378450000 7528 c6052378450001 "
                "6a0d ff15f0164500 833dd075450000 750b 6a00 e8ffddfeff "
                "83c404 c3 e926e4feff c3")
            if toggle_revision >= 3:
                # Fall back to a borderless window if the native renderer
                # declines fullscreen. Save its window style and bounds.
                struct.pack_into("<I",image,0x1f8,0x4ff40)
                struct.pack_into("<I",image,0x248,0x38c0)
                helper = bytes.fromhex(
                    "833dbc754500007444803d2378450000753bc60523784500016a0dff15f0164500"
                    "833da078450000751c833dd07545000075156a00e8f6ddfeff83c404"
                    "833dd0754500007507eb08e913e4feffc3")
                image[0x50e80:0x50e80+len(BORDERLESS_CODE)] = BORDERLESS_CODE
            if toggle_revision >= 4:
                # The focused child window has its own system-key handler.
                # Handle Alt+Enter there before Fusion looks up accelerators.
                assert image[0x40b4d:0x40b52] == bytes.fromhex("a1bc754500")
                struct.pack_into("<I",image,0x1f8,0x4ff80)
                image[0x40b4d:0x40b52] = struct.pack("<Bi",0xe9,0x50f40-0x40b52)
                dispatch = bytes.fromhex(
                    "83ff0d 7522 81fe04010000 751a f7c300000020 7412 f7c300000040 7505 "
                    "e8cefeffff e92bfcfeff a1bc754500 e9e1fbfeff")
                image[0x50f40:0x50f40+len(dispatch)] = dispatch
                helper = bytes.fromhex(
                    "833dbc754500007428803d2378450000751fc60523784500016a0dff15f0164500"
                    "833dd0754500007502eb24e92fe4feffc3")
            image[0x50e30:0x50e30+len(helper)] = helper
        image[0x50c50:0x50c50+len(code)] = code
        # Consume the shortcut's Enter press in the fixed navigation poll.
        if image[0x50c40]:
            p = image.index(bytes.fromhex("ff15f0164500"),0x50bc0,0x50c40)
            poll = 0x50da0 if toggle_revision >= 2 else 0x50ce0
            image[p:p+6] = struct.pack("<BiB",0xe8,poll-p-5,0x90)
            code = bytes.fromhex("ff742404 ff15f0164500 837c24040d 7517 "
                                 "803d2378450000 740e 6685c0 7807 c6052378450000 31c0 c20400")
            if toggle_revision == 1:
                # Poll Alt as well, since menu polling can precede dispatch.
                code = bytes.fromhex(
                    "ff742404 ff15f0164500 837c24040d 7526 50 6a12 ff15f0164500 "
                    "6685c0 58 7815 803d2378450000 740e 6685c0 7807 "
                    "c6052378450000 31c0 c20400")
            elif toggle_revision >= 2:
                code = bytes.fromhex(
                    "ff742404 ff15f0164500 837c24040d 7533 50 6a12 ff15f0164500 "
                    "6685c0 58 790d 66a90180 7407 e865000000 eb15 "
                    "803d2378450000 740e 6685c0 7807 c6052378450000 31c0 c20400")
            image[poll:poll+len(code)] = code
    assert len(image) == len(runtime)
    return bytes(image)

def control_labels(blob, legacy=False):
    # Both players use the same three bitmap labels. Keep the original
    # SET headings while exchanging the WASD and arrow key layouts.
    bank = 1811759
    index = 17779641
    offsets = bytearray(zlib.decompress(blob[index+16:17781175]))
    labels = {}
    for handle in (44, 48, 269):
        pos = bank + 4 + struct.unpack_from("<I", offsets, handle*4)[0]
        assert struct.unpack_from("<I", blob, pos)[0] == handle
        labels[handle] = zlib.decompress(blob[pos+12:pos+12+struct.unpack_from("<I",blob,pos+8)[0]])

    def stride(record):
        return ((struct.unpack_from("<H", record, 12)[0]+1)//2)*6

    changed = {}
    for handle, layout in ((44,269),(269,44)):
        record = bytearray(labels[layout])
        for y in range(48):
            src = 32 + y*stride(labels[handle]) + 110*3
            dst = 32 + y*stride(record) + 110*3
            record[dst:dst+330] = labels[handle][src:src+330]
        changed[handle] = record

    # The second layout needs four new key legends. Reuse N from the
    # original WASD legend and supply small bitmap glyphs for M and OEM keys.
    record = bytearray(labels[48])
    pitch = stride(record)
    for y in range(170):
        dst = 32 + y*pitch + 310*3
        record[dst:dst+68*3] = bytes(68*3)
    for y in range(30):
        src = 32 + (y+96)*stride(labels[269]) + 332*3
        dst = 32 + (y+36)*pitch + 328*3
        record[dst:dst+120] = labels[269][src:src+120]

    def glyph(rows, left, top):
        pixels = [(left+x*2+i,top+y*2+j) for y,row in enumerate(rows)
                  for x,c in enumerate(row) if c=="#" for i in range(2) for j in range(2)]
        for y in range(top-10,top+len(rows)*2+10):
            for x in range(left-10,left+len(rows[0])*2+10):
                dist = min((x-u)**2+(y-v)**2 for u,v in pixels)
                color = (208,226,115) if not dist else tuple(int(n*max(0,100-dist)**2//10000)
                                                              for n in (63,41,4))
                p = 32 + y*pitch + x*3
                record[p:p+3] = bytes(map(max,record[p:p+3],color))
    glyph(["##....##","###..###","########","##.##.##","##....##","##....##","##....##","##....##"],340,75)
    glyph([".##",".##","..#",".#.","#.."],344,115)
    glyph(["##","##"],345,148)
    changed[48] = record
    if not legacy:
        # Set 1 uses the WASD layout. Preserve its Space Bar legend.
        record = changed[44]
        pitch = stride(record)
        for y in range(30,126):
            dst = 32 + y*pitch + 324*3
            record[dst:dst+60*3] = bytes(60*3)
        glyph(["##....##"]*3 + ["########"] + ["##....##"]*4,344,45)
        glyph(["......##"]*5 + ["##....##","##....##",".######."],344,72)
        glyph(["##....##","##...##.","##..##..","#####...",
               "#####...","##..##..","##...##.","##....##"],344,102)

    # Rebuild Fusion's relative index so the sound bank stays independent.
    out = bytearray(blob[:bank+12])
    pos = bank+12
    while pos < index:
        handle, raw, packed = struct.unpack_from("<III", blob, pos)
        assert struct.unpack_from("<I",offsets,handle*4)[0] == pos-bank-4
        struct.pack_into("<I", offsets, handle*4, len(out)-bank-4)
        if handle in changed:
            record = changed[handle]
            stream = zlib.compress(record,9)
            out += struct.pack("<III",handle,len(record),len(stream)) + stream
        else:
            out += blob[pos:pos+12+packed]
        pos += 12+packed
    struct.pack_into("<I",out,bank+4,len(out)-bank-8)
    packed = zlib.compress(offsets,9)
    out += struct.pack("<HHIII",0x5555,1,len(packed)+8,len(offsets),len(packed)) + packed
    return bytes(out) + blob[17781175:]

def menu_back_events(events):
    events = bytearray(events)
    escape = events[28474:28498]
    assert escape[20:22] == b"\x1b\0"
    extra = bytearray()
    def split_group(offset):
        end = offset - struct.unpack_from("<h", events, offset)[0]
        cursor = offset+14
        conditions = []
        for _ in range(events[offset+2]):
            size = struct.unpack_from("<H",events,cursor)[0]
            conditions.append(events[cursor:cursor+size])
            cursor += size
        return conditions, events[cursor:end]

    def add_back(offset, conditions, actions):
        group = bytearray(events[offset:offset+14])
        group[2] = len(conditions)+1
        group[4:14] = bytes.fromhex("00200000010000000000")
        group += escape + b"".join(conditions) + actions
        struct.pack_into("<h",group,0,-len(group))
        extra.extend(group)

    conditions, actions = split_group(56360)
    add_back(56360, conditions[2:3], actions)
    # Use the existing transition that redraws and shows the main menu.
    _, main_menu = split_group(247426)
    for screen in (2, 5):
        guard = bytearray(conditions[2])
        struct.pack_into("<I",guard,len(guard)-8,screen)
        add_back(247426,[guard],main_menu)
    # Reuse the game's existing parent-selection transitions for the
    # two mode submenus. Drop the cursor-position requirement.
    for offset in (282692,283988):
        guards, actions = split_group(offset)
        add_back(offset,guards[:1],actions)
    for offset in (151654,167776):
        guards, actions = split_group(offset)
        add_back(offset,guards[2:],actions)
    # Require the title screen for the original Escape-to-quit action.
    # Select still uses the same event and its original object guard.
    guard = bytearray(events[56360+14+16+38:56360+14+16+38+46])
    struct.pack_into("<I",guard,38,0)
    quit_size = struct.unpack_from("<h",events,28460)[0]
    struct.pack_into("<h",events,28460,quit_size-len(guard))
    events[28462] += 1
    events[28544:28544] = guard
    assert events[-4:] == b"<<ER"
    events[-4:-4] = extra
    for tag in (b"ERes",b"ERev"):
        pos = events.index(tag)+4
        old = struct.unpack_from("<I",events,pos)[0]
        struct.pack_into("<I",events,pos,old+len(extra)+len(guard))
    return events

def keyboard_data(legacy=False, back=False, presets=True):
    keys = bytearray(menu)
    for player in range(2 if presets else 0):
        for preset, bindings in enumerate(PRESETS):
            if legacy and preset == 0:
                bindings = (87,83,65,68,78,86,32,66)
            group = 161318 + (player*3+preset)*412
            for action, key in enumerate(bindings):
                pos = group + 76 + 42*action
                assert struct.unpack_from("<HhhH", keys, pos) == (42,-7,9,player)
                assert keys[pos+26] == action
                struct.pack_into("<H", keys, pos+38, key)
    if back:
        keys = menu_back_events(keys)
    stream = zlib.compress(keys,9)
    for level in (9,8,7):
        compressor = zlib.compressobj(9,zlib.DEFLATED,15,level)
        candidate = compressor.compress(keys)+compressor.flush()
        if len(candidate)<len(stream):
            stream = candidate
    capacity = menu_end-menu_start
    growth = max(0,len(stream)-capacity)
    prefix = bytearray(result[:menu_start-8])
    if growth:
        # Move unused padding from the patched Logo event chunk to Menu.
        # Keep every later frame and bank at its original file offset.
        assert growth <= end-start-len(packed)
        for pos in (1645734,offset+4):
            struct.pack_into("<I",prefix,pos,struct.unpack_from("<I",prefix,pos)[0]-growth)
        for pos in (1649783,menu_start-12):
            struct.pack_into("<I",prefix,pos,struct.unpack_from("<I",prefix,pos)[0]+growth)
        del prefix[end-growth:end]
    blob = (bytes(prefix) + struct.pack("<II",len(keys),len(stream))
            + stream.ljust(capacity+growth,b"\0") + result[menu_end:])
    blob = blob[:1811755] + struct.pack("<I",checksum(blob)) + blob[1811759:]
    return control_labels(blob, legacy) if presets else blob


def package(runtime, blob):
    stream = zlib.compress(runtime, 9)
    # Fusion stores the runtime length and total package size separately.
    image = bytearray(standard_user(result[:364544]) + result[364544:runtime_start])
    if len(stream) > capacity:
        growth = len(stream) - capacity
        struct.pack_into("<I", image, runtime_start-4, len(stream))
        struct.pack_into("<I", image, 364556, 0x133792 + growth)
    return bytes(image) + stream.ljust(capacity, b"\0") + blob[runtime_end:]

def recognized(current):
    if hashlib.sha256(current).hexdigest() == "e0d51a18ba3429e177db2bc510c0144c7474e9afcefcda9580e132ef9fffb66b":
        return True
    if hashlib.sha256(current).hexdigest() == "a342fa5c3a4091e12cbc6ae379e995db931d3ef425ca7c97befcfddc2d93ff32":
        return True
    if hashlib.sha256(current).hexdigest() == "0aefbe24be0ace0119ab77c5b50a7690c3bf6f5cb0cbaf68fcc3772a83e7bd9a":
        return True
    if hashlib.sha256(current).hexdigest() == "91978006de7f5dff85db2c65621cf8c3b4c6d900834d386c2ea1bd6ba6eed1f1":
        return True
    if hashlib.sha256(current).hexdigest() == "4f0ec34c74fbf910f418cba9310043e21bbc23d0cade8bc4a48ac5117c0bf1b6":
        return True
    if hashlib.sha256(current).hexdigest() == "2517b8432043700b3e02e9aa48bc2ef32a7cc5802f835cbc88aef9f033a97109":
        return True
    if current == previous:
        return True
    if len(current) < runtime_end:
        return False
    size = struct.unpack_from("<I", current, runtime_start-4)[0]
    if not capacity <= size <= capacity + 4096:
        return False
    try:
        old = zlib.decompress(current[runtime_start:runtime_start+size])
    except zlib.error:
        return False
    if len(old) != len(base_runtime):
        return False
    keyboard = old[0x1f6bb] == 0xe9
    candidate = base_runtime
    if old[0x50830]:
        button = old[0x50877] + 1
        select = old[0x50925] + 1 if old[0x50920] else None
        if button > 32 or (select and select > 32):
            return False
        candidate = controller_runtime(button, select)
    if keyboard:
        candidate = keyboard_runtime(candidate, legacy=old[0x509db] == 0x85)
    if old[0x47c57] == 0xe9:
        candidate = menu_runtime(candidate, keys=bool(old[0x50c40]),
                                 start=bytes.fromhex("803d2078450001") in old[0x50bc0:0x50c40])
    revision = (4 if old[0x50f40] else 3 if old[0x50e80] else 2 if old[0x50e30]
                else int(bytes.fromhex("6a12ff15f0164500") in old[0x50ce0:0x50d20]))
    candidate = window_runtime(candidate, bool(old[0x50c50]), old[0x42b62]==0x90,
                               toggle_revision=revision)
    if bytes.fromhex("66817ef40304") in old[0x50950:0x509a0] or old[0x50fa1] == 3:
        candidate = back_runtime(candidate)
    if old[0x50f80]:
        candidate = character_select_runtime(candidate)
    if old[0x50fa8]:
        candidate = startup_fullscreen_runtime(candidate)
    if old[0x50de8]:
        candidate = gamepad_face_runtime(candidate)
    if old != candidate:
        return False
    return any(current == package(old, blob) for blob in (
        keyboard_data(back=True,presets=keyboard),
        keyboard_data() if keyboard else result,
        keyboard_data(legacy=True) if keyboard else result,
    ))

def back_runtime(runtime):
    image = bytearray(runtime)
    if image[0x50920]:
        pos = image.index(bytes.fromhex("66817ef40204"),0x50950,0x509a0)
        image[pos+4] = 3
    return bytes(image)

def character_select_runtime(runtime):
    image = bytearray(runtime)
    # Match the character-select Escape event by its group shape and
    # object 7 state (666). Stage select uses state 707 and is excluded.
    original = image[0x50979:0x5097f]
    assert original in (bytes.fromhex("66817ef40204"), bytes.fromhex("66817ef40304"))
    code = bytes.fromhex("66817ef40209 7515 66837e1e07 750e 817e3e9a020000 7505"
                         "e9f1f9ffff") + original + bytes.fromhex("e9d7f9ffff")
    assert not any(image[0x50f80:0x50f80+len(code)])
    image[0x50f80:0x50f80+len(code)] = code
    image[0x50979:0x5097f] = struct.pack("<BiB",0xe9,0x50f80-0x5097e,0x90)
    struct.pack_into("<I",image,0x1f8,0x4ffb0)
    return bytes(image)

def startup_fullscreen_runtime(runtime):
    image = bytearray(runtime)
    # After the title scene first receives focus, keep native fullscreen
    # if active. Otherwise restore a normal window and fill the display.
    assert image[0x1f5bc:0x1f5c2] == bytes.fromhex("5357894c2410")
    assert not any(image[0x50fa8:0x51000])
    struct.pack_into("<I",image,0x1f8,0x50000)
    struct.pack_into("<I",image,0x248,0x38c0)
    image[0x50e80:0x50e80+len(BORDERLESS_CODE)] = BORDERLESS_CODE
    image[0x1f5bc:0x1f5c2] = struct.pack("<BiB",0xe9,0x50fa8-0x1f5c1,0x90)
    code = bytes.fromhex(
        "803db8784500007543a1bc75450083b8f0010000017535c605b878450001"
        "833dd075450000752560a19875450050ff152817450085c0740e6a09"
        "ff3598754500ff155c174500e88dfeffff615357894c2410e9c3e5fcff")
    assert 0x50fa8+len(code) <= 0x51000
    image[0x50fa8:0x50fa8+len(code)] = code
    return bytes(image)

def gamepad_face_runtime(runtime):
    image = bytearray(runtime)
    # The joystick loop puts direction in the low nibble of BL and the
    # four physical buttons in the high nibble. Remap only the latter.
    assert image[0x5093e:0x50943] == bytes.fromhex("e972edfcff")
    assert not any(image[0x50de8:0x50e10])
    image[0x5093e:0x50943] = struct.pack("<Bi",0xe9,0x50de8-0x50943)
    code = bytes.fromhex("0fb6c3 c1e804 80e30f 0a98000e4500")
    code += struct.pack("<Bi",0xe9,0x1f6b5-(0x50de8+len(code)+5))
    image[0x50de8:0x50de8+len(code)] = code
    # Xbox A, B, X, Y are the first four Windows joystick buttons.
    # Fusion expects Strong, Fast, T.W., Lunge in increasing bit order.
    image[0x50e00:0x50e10] = bytes(
        sum(mapped for bit, mapped in enumerate((0x40,0x10,0x20,0x80)) if mask & (1 << bit))
        for mask in range(16)
    )
    return bytes(image)

runtime = base_runtime if args.no_gamepad else controller_runtime(args.start_button, args.select_button)
blob = result
if not args.no_keyboard:
    runtime = keyboard_runtime(runtime)
    blob = keyboard_data()
if not args.no_menu_keys or not args.no_gamepad:
    runtime = menu_runtime(runtime, keys=not args.no_menu_keys, start=not args.no_gamepad)
if not args.no_menu_keys:
    runtime = back_runtime(runtime)
    blob = keyboard_data(back=True,presets=not args.no_keyboard)
runtime = window_runtime(runtime, not args.no_alt_enter, not args.no_window_fixes)
if not args.no_gamepad and not args.no_menu_keys:
    runtime = character_select_runtime(runtime)
runtime = startup_fullscreen_runtime(runtime)
if not args.no_gamepad and not args.no_gamepad_remap:
    runtime = gamepad_face_runtime(runtime)
output = package(runtime, blob)
assert zlib.decompress(output[runtime_start:]) == runtime
assert output[1623922+len(output)-len(blob):] == blob[1623922:]
if target.exists():
    current = target.read_bytes()
    if current != output:
        if not recognized(current):
            raise SystemExit("Different output already exists. No changes made.")
        import tempfile
        with tempfile.NamedTemporaryFile(dir=root, delete=False) as out:
            temp = Path(out.name)
            out.write(output)
        try:
            temp.replace(target)
        except PermissionError:
            temp.unlink()
            raise SystemExit("Close DeathCargo-Direct.exe and retry. Output unchanged.")
else:
    with target.open("xb") as out:
        out.write(output)
print(target, hashlib.sha256(target.read_bytes()).hexdigest())
print("Alt+Enter", not args.no_alt_enter, "| Window fixes", not args.no_window_fixes)
print("Fixed menu keys disabled" if args.no_menu_keys else "Menu arrows and Enter enabled outside character select.")
print("Original keyboard" if args.no_keyboard else "Keyboard presets and shared input enabled.")
print("Original gamepad controls" if args.no_gamepad else
      f"D-pad enabled. Start ({args.start_button}) confirms menu selections and pauses matches. "
      f"Select ({args.select_button}) "
      + ("returns to the main menu from a paused match and quits the game from the main menu."
         if args.no_menu_keys else
         "acts as Escape on the character selection screen, returns to the main menu from a paused match, "
         "and quits the game from the main menu."))
if not args.no_gamepad and not args.no_gamepad_remap:
    print("Xbox face buttons: X Fast, Y Lunge, B Strong, A T.W.")
