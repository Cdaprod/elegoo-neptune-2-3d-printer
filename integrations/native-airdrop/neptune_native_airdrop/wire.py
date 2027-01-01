"""Bounded modern AirDrop dvzip decoding into a private CPIO stream."""

import zlib

from .spool import MAX_WIRE


def decode_dvzip(source, output):
    source.seek(0)
    total = 0
    for _ in range(8192):
        header = source.read(4)
        if not header:
            if not total:
                raise ValueError("Empty dvzip")
            output.seek(0)
            return
        if len(header) != 4:
            raise ValueError("Truncated dvzip frame")
        length = int.from_bytes(header, "big")
        if not 0 < length <= MAX_WIRE:
            raise ValueError("Invalid dvzip frame length")
        decoder = zlib.decompressobj()
        while length:
            block = source.read(min(length, 65536))
            if not block:
                raise ValueError("Truncated dvzip frame")
            length -= len(block)
            try:
                while block:
                    decoded = decoder.decompress(block, min(65536, MAX_WIRE - total + 1))
                    total += len(decoded)
                    if total > MAX_WIRE or decoder.unused_data:
                        raise ValueError("Invalid or oversized dvzip output")
                    output.write(decoded)
                    block = decoder.unconsumed_tail
            except zlib.error as error:
                raise ValueError("Invalid dvzip compression") from error
        if not decoder.eof:
            raise ValueError("Incomplete dvzip compression")
    raise ValueError("Too many dvzip frames")
