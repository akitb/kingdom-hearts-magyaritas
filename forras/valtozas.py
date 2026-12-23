"""KH1 binary differences. All inputs are local, decompressed text or font resources."""
import hashlib
from pathlib import Path
import struct
from zipfile import ZipFile


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def restore(data, meta, z, reverse=False):
    """Reuse the original prefix/suffix. In the middle store byte differences modulo 256."""
    old, new, size, prefix, suffix, key = meta
    if reverse:
        old, new = new, old
        require(len(data) == size, 'Az indexméret hibás.')
    require(sha(data) == old, 'Másik verzióhoz készült a fordítás.')
    diff = z.read('d/' + key)
    require(sha(diff) == key and len(diff) == size - prefix - suffix, 'Sérült különbségfájl.')
    src = data[prefix:len(data)-suffix] or b'\x00'
    if len(src) < len(diff):
        src *= 1 + len(diff) // len(src)
    if reverse:
        body = bytes((x-y) & 255 for x,y in zip(src, diff))
    else:
        body = bytes((x+y) & 255 for x,y in zip(src, diff))
    result = data[:prefix] + body + data[len(data)-suffix:]
    require(len(result) == size and sha(result) == new, 'Nem egyezik az elkészült adat.')
    return result


def make_tail(root, spec, z, dest):
    """Build the additional archive entries from the player's own game."""
    from pkg import Archive, pad16
    from pack import rebuild
    a = Archive(spec['rel'], root=str(root))
    try:
        index = bytearray(a.hed)
        base = spec['pkg_size']
        with dest.open('xb') as f:
            f.write(bytes(pad16(base)))
            for row, main, changes in spec['edits']:
                e = a.entries[row]
                orig = restore(a.original(e), main, z) if main else None
                assets = {}
                if changes:
                    for name, buf in a.remastered(e, changes.__contains__):
                        assets[name] = restore(buf, changes[name], z)
                require(len(assets) == len(changes), 'Hiányzó nyelvi adat.')
                blob, length = rebuild(a, e, orig, assets)
                blob += bytes(pad16(len(blob)))
                struct.pack_into('<qii', index, row*32+16, base+f.tell(), len(blob), length)
                f.write(blob)
        require(sha(index) == spec['hed_new'], 'Az új tartalomjegyzék eltér a várttól.')
        require(dest.stat().st_size == spec['new_size']-base, 'Az új fájl mérete hibás.')
        with dest.open('rb') as f:
            require(hashlib.file_digest(f, 'sha256').hexdigest() == spec['add'], 'Eltér a létrehozott játékadat.')
        return bytes(index)
    finally:
        a.f.close()
