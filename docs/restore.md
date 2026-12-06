# Restoring the full flash backup

`backups/bruce-full-backup-YYYYMMDD.bin` is a raw 16 MB image of the whole flash
(bootloader, partition table, app, filesystem) of a T-Embed CC1101 Plus running Bruce.
It is stored locally and is not committed.

## Verify

```bash
shasum -a 256 -c backups/bruce-full-backup-YYYYMMDD.bin.sha256
```

## Restore

1. Connect the device over USB.
2. Hold the wheel (BOOT), press and release RST, release the wheel.
3. Write the image:

```bash
esptool.py --chip esp32s3 --port /dev/cu.usbmodem1101 --baud 460800 \
  write_flash 0x0 backups/bruce-full-backup-YYYYMMDD.bin
```

4. Press RST. The device boots the original firmware.

Writing at `0x0` overwrites everything, including any custom firmware.
The microSD card is not affected.
