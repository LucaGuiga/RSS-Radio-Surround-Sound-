"""Read-only check of what is flashed on the XM125, through the STM32 ROM bootloader.

Put the XM125 in bootloader mode first: hold BOOT, press and release RST, then release BOOT.
Nothing is written to the module. At the end it jumps back to the app (same as pressing RST).

Usage: python read_xm125.py /dev/cu.usbserial-10
"""
import re
import sys
import time
from pathlib import Path

import serial

ACK, NACK = 0x79, 0x1F
FLASH = 0x08000000
FLASH_SIZE = 128 * 1024          # STM32L431CB: 128 kB (XM125 datasheet, 2.2)


def xor(bs):
    c = 0
    for b in bs:
        c ^= b
    return c


class Boot:
    def __init__(self, port):
        self.s = serial.Serial(port, 115200, parity=serial.PARITY_EVEN, timeout=1)
        self.s.dtr = self.s.rts = False

    def ack(self, what):
        r = self.s.read(1)
        if not r:
            raise RuntimeError(f"{what}: no reply")
        if r[0] != ACK:
            raise RuntimeError(f"{what}: refused (0x{r[0]:02x})")

    def sync(self):
        self.s.reset_input_buffer()
        self.s.write(b"\x7f")
        r = self.s.read(1)
        if r and r[0] in (ACK, NACK):     # NACK here means "already synced"
            return
        raise RuntimeError("no reply to sync: the module is not in bootloader mode")

    def cmd(self, c, what):
        self.s.write(bytes([c, c ^ 0xFF]))
        self.ack(what)

    def get_id(self):
        self.cmd(0x02, "Get ID")
        n = self.s.read(1)[0] + 1
        pid = self.s.read(n)
        self.ack("Get ID end")
        return int.from_bytes(pid, "big")

    def get_version(self):
        self.cmd(0x01, "Get version")
        data = self.s.read(3)
        self.ack("Get version end")
        return data[0]

    def read(self, addr, n):
        self.cmd(0x11, "Read memory (refused usually means read protection is on)")
        a = addr.to_bytes(4, "big")
        self.s.write(a + bytes([xor(a)]))
        self.ack("Read address")
        self.s.write(bytes([n - 1, (n - 1) ^ 0xFF]))
        self.ack("Read length")
        data = self.s.read(n)
        if len(data) != n:
            raise RuntimeError(f"short read at 0x{addr:08x}")
        return data

    def go(self, addr):
        self.cmd(0x21, "Go")
        a = addr.to_bytes(4, "big")
        self.s.write(a + bytes([xor(a)]))
        self.ack("Go address")


def main():
    port = sys.argv[1] if len(sys.argv) > 1 else "/dev/cu.usbserial-10"
    out = Path(__file__).with_name("xm125_flash.bin")
    b = Boot(port)
    b.sync()
    print("Bootloader: answering")
    v = b.get_version()
    print(f"Bootloader version: {v >> 4}.{v & 0xF}")
    pid = b.get_id()
    print(f"Chip ID: 0x{pid:03x}" + ("  (STM32L43x/L44x, matches STM32L431)" if pid == 0x435 else "  (unexpected)"))

    data = bytearray()
    t = time.time()
    for addr in range(FLASH, FLASH + FLASH_SIZE, 256):
        data += b.read(addr, 256)
    out.write_bytes(data)
    print(f"Read {len(data) // 1024} kB of flash in {time.time() - t:.1f} s -> {out}")

    used = len(data.rstrip(b"\xff"))
    print(f"Flash in use: about {used // 1024} kB of 128 kB")
    strings = {s.decode() for s in re.findall(rb"[ -~]{5,}", bytes(data))}
    keys = ("distance", "presence", "detector", "i2c", "uart", "a121", "acconeer", "version", "xm125", "ref_app")
    hits = sorted(s for s in strings if any(k in s.lower() for k in keys))
    print(f"\nTelling strings ({len(hits)}):")
    for s in hits[:80]:
        print("  ", s)
    low = " ".join(hits).lower()
    verdict = ("DISTANCE detector app" if "distance" in low and "presence" not in low else
               "PRESENCE detector app" if "presence" in low and "distance" not in low else
               "unclear (mentions both or neither), see strings above")
    print(f"\nLooks like: {verdict}")

    b.go(FLASH)
    print("Started the app again.")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        print("Stopped:", e)
        sys.exit(1)
