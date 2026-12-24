"""Kingdom Hearts HD 1.5+2.5 ReMIX – magyarítás a Windows-verzióhoz."""
import argparse
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import winreg
import zipfile

from valtozas import make_tail, require, restore, sha

HERE = Path(__file__).resolve().parent
DATA = HERE / 'forditas.khhu'
DIGEST = '@DIGEST@'
TITLE = 'KINGDOM HEARTS -HD 1.5+2.5 ReMIX-'
KH1 = {'dt/kh1_first','dt/kh1_second','dt/kh1_third','dt/kh1_fourth','dt/Theater'}
KH2 = {'dt/kh2_first','dt/kh2_fifth'}
BBS = {'dt/bbs_first','dt/bbs_third','dt/bbs_fourth'}
SETS = {'KH1':KH1, 'ReCoM':{'dt/Recom'}, 'KH2':KH2, 'DaysReCoded':{'Mare'}, 'BbS':BBS, 'Kozos':KH1|KH2|BBS|{'dt/Recom','Mare','SettingMenu'}}
CHUNK = 4 * 1024 * 1024


def steam_images():
    roots = set()
    for hive, key, field in (
        (winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam', 'SteamPath'),
        (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Valve\Steam', 'InstallPath'),
        (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Valve\Steam', 'InstallPath')
    ):
        try:
            with winreg.OpenKey(hive, key) as k:
                roots.add(Path(winreg.QueryValueEx(k, field)[0]))
        except OSError:
            continue
    libraries = set(roots)
    for steam in roots:
        try:
            vdf = (steam/'steamapps/libraryfolders.vdf').read_text('utf-8-sig')
        except OSError:
            continue
        for match in re.finditer(r'"path"\s+"([^"]+)"', vdf):
            libraries.add(Path(match[1].replace('\\\\','\\')))
    for library in sorted(libraries):
        image = library/'steamapps'/'common'/TITLE/'Image'
        if (image/'dt/kh1_first.hed').is_file():
            yield image


def find_image():
    loc = list(steam_images())
    if len(loc) == 1:
        return loc[0]
    for i, folder in enumerate(loc, 1):
        print(f'{i}. {folder}')
    if loc:
        response = input('Melyik példányt használod? Írd be a sorszámot: ').strip()
        require(response.isdigit() and 1 <= int(response) <= len(loc), 'Hibás sorszám.')
        return loc[int(response)-1]
    raw = input('Add meg a játék Image mappájának teljes útvonalát: ').strip().strip('"')
    require(raw and Path(raw).is_absolute(), 'Hiányzik az Image mappa útvonala.')
    return Path(raw)


def game_closed():
    tasklist = Path(os.environ['SystemRoot'])/'System32/tasklist.exe'
    output = subprocess.check_output([str(tasklist), '/fo', 'csv', '/nh'])
    require(not any(line.lower().startswith((b'"kingdom hearts', b'"waittitleproject.exe"'))
                    for line in output.splitlines()), 'Zárd be a játékot és az indítóját, majd próbáld újra.')


def digest(f, offset, length):
    f.seek(offset)
    h = hashlib.sha256()
    while length:
        data = f.read(min(length, CHUNK))
        require(data, 'Hiba a fájl olvasása közben.')
        h.update(data)
        length -= len(data)
    return h.hexdigest()


@dataclass
class Entry:
    spec: dict
    pkg: Path
    hed: Path
    before: bytes
    extended: bool
    active: bool
    after: bytes = b''
    tail: Path = None
    handle: object = None

    @property
    def base(self):
        return self.spec['pkg_size']

    @property
    def extra(self):
        return self.spec['new_size'] - self.base

    @property
    def label(self):
        return self.spec['rel']


def inspect(root, spec):
    rel = spec['rel']
    pkg, hed = (root/(rel+ext) for ext in ('.pkg','.hed'))
    for p in (pkg, hed):
        require(p.is_file(), f'Hiányzó fájl: {p}')
        require(p.resolve() == p and p.stat().st_nlink == 1, f'Hivatkozás helyett rendes játékfájl szükséges: {p}')
    before = hed.read_bytes()
    active = sha(before) == spec['hed_new']
    size = pkg.stat().st_size
    extended = size == spec['new_size']
    msg = f'Eltérő verzió, másik mod vagy hibás játékfájl ({rel}). Ellenőrizd a játék fájljait a Steamben.'
    require(active or sha(before) == spec['hed_orig'], msg)
    require(extended or (size == spec['pkg_size'] and not active), msg)
    item = Entry(spec,pkg,hed,before,extended,active)
    with pkg.open('rb') as f:
        require(digest(f,0,item.base) == spec['pkg_orig'], msg)
        if extended:
            require(digest(f,item.base,item.extra) == spec['add'], msg)
    return item


@contextmanager
def writable(path):
    was_readonly = not (path.stat().st_mode & stat.S_IWRITE)
    if was_readonly:
        path.chmod(stat.S_IWRITE)
    try:
        yield
    finally:
        if was_readonly:
            path.chmod(stat.S_IREAD)


def replace_index(entry, data, tmp):
    if entry.hed.read_bytes() == data:
        return
    q = tmp/(entry.hed.name+'.tmp')
    with q.open('wb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(q,entry.hed)
    require(entry.hed.read_bytes()==data, 'Hibás tartalomjegyzék: '+entry.label)


def apply_state(e, index, extended, tmp):
    # Deactivate the new index before shortening a file. Activate only after a full read-back.
    f = e.handle
    size = f.seek(0,os.SEEK_END)
    if len(index) and sha(index) == e.spec['hed_orig']:
        replace_index(e,index,tmp)
    if not extended and size > e.base:
        f.truncate(e.base)
        f.flush()
        os.fsync(f.fileno())
    if extended and size != e.base+e.extra:
        require(e.tail is not None, 'Hiányzik az ideiglenes fájl.')
        f.seek(e.base)
        with e.tail.open('rb') as inp:
            shutil.copyfileobj(inp,f,CHUNK)
        f.flush()
        os.fsync(f.fileno())
        require(digest(f,e.base,e.extra)==e.spec['add'], 'Írási hiba: '+e.label)
    require(f.seek(0,os.SEEK_END)==e.base+(e.extra if extended else 0),'Méreteltérés: '+e.label)
    replace_index(e,index,tmp)


def outdated(root, info):
    """Files still holding an earlier public version of this translation."""
    rels = {s['rel'] for s in info['files']}
    for old in info.get('elozo',[]):
        require(old['rel'] in rels, 'Hibás fájllista.')
        hed, pkg = (root/(old['rel']+ext) for ext in ('.hed','.pkg'))
        if not (hed.is_file() and pkg.is_file()):
            continue
        if sha(hed.read_bytes()) not in (old['hed_new'],old['hed_orig']) or pkg.stat().st_size != old['new_size']:
            continue
        # Two versions can share the same index and size, only the added data tells them apart.
        with pkg.open('rb') as f:
            if digest(f,old['pkg_size'],old['new_size']-old['pkg_size']) == old['add']:
                yield old


def process(root, z, specs, remove, check=False):
    todo = []
    for spec in specs:
        print('Ellenőrzés:',spec['rel'],flush=True)
        a = inspect(root,spec)
        print('  '+('magyar' if a.active else 'angol'))
        if (remove and a.extended) or (not remove and not a.active):
            todo.append(a)
    if check or not todo:
        return False
    need = sum(x.extra*(1 if remove else 2) for x in todo) + 32*1024**2
    require(shutil.disk_usage(root).free>=need, f'Legalább {need//1024**2+1} MB szabad terület kell a játék meghajtóján.')
    with tempfile.TemporaryDirectory(dir=root,prefix='KH-hu-') as name, ExitStack() as stack:
        tmp=Path(name)
        for e in todo:
            e.tail = tmp/(e.pkg.name+'.part')
            if remove:
                e.after = restore(e.before,e.spec['index'],z,True) if e.active else e.before
                with e.pkg.open('rb') as src, e.tail.open('xb') as bak:
                    src.seek(e.base)
                    shutil.copyfileobj(src,bak,CHUNK)
                with e.tail.open('rb') as bak:
                    require(digest(bak,0,e.extra) == e.spec['add'],'Hibás ideiglenes másolat.')
            elif e.extended:
                e.after = restore(e.before,e.spec['index'],z)
            else:
                print('Összeállítás:',e.label,flush=True)
                e.after = make_tail(root,e.spec,z,e.tail)
        game_closed()
        for e in todo:
            stack.enter_context(writable(e.pkg))
            stack.enter_context(writable(e.hed))
            e.handle = stack.enter_context(e.pkg.open('r+b'))
            require(e.hed.read_bytes()==e.before and e.handle.seek(0,os.SEEK_END)==e.base+(e.extra if e.extended else 0),
                    'Időközben változott a játék. Próbáld újra.')
        started = []
        try:
            for e in todo:
                started.append(e)
                apply_state(e,e.after,not remove,tmp)
                print('Kész:',e.label,flush=True)
        except BaseException as ex:
            failed = []
            for e in reversed(started):
                try:
                    apply_state(e,e.before,e.extended,tmp)
                except BaseException:
                    failed.append(e.label)
            if failed:
                raise RuntimeError('A Steam fájlellenőrzése szükséges: '+', '.join(failed)) from ex
            print('Visszaállítottam a művelet előtti állapotot.')
            raise
    return True


def install(root, remove=False, check=False):
    root = root.resolve(strict=True)
    require(root.is_dir(),'Nincs ilyen mappa.')
    print('Játékmappa:',root)
    require(sha(DATA.read_bytes())==DIGEST,'A magyarítás adatfájlja sérült. Csomagold ki újra a teljes ZIP-et.')
    with zipfile.ZipFile(DATA) as z:
        info = json.loads(z.read('manifest.json'))
        require(info['format']==1 and info['package'] in SETS,'Ismeretlen csomag.')
        allowed = SETS[info['package']]
        require(len(info['files'])==len(allowed) and {a['rel'] for a in info['files']}==allowed, 'Hibás fájllista.')
        old = list(outdated(root,info))
        if old:
            print('Régebbi magyar változat van telepítve.' if check else 'A régebbi magyar változat eltávolítása:')
            process(root,z,old,True,check)
        skip = {s['rel'] for s in old} if check or remove else set()
        changed = process(root,z,[s for s in info['files'] if s['rel'] not in skip],remove,check)
    if check:
        print('Az ellenőrzés sikerült. Semmit sem módosítottam.')
    elif remove:
        print('A csomagot eltávolítottam.' if changed or old else 'Már az eredeti állapot van beállítva.')
    else:
        print('Sikerült a telepítés. A játék nyelve maradjon angol.' if changed else 'Ez a magyarítás már telepítve van.')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--image',type=Path)
    parser.add_argument('--remove',action='store_true')
    parser.add_argument('--check',action='store_true')
    args=parser.parse_args()
    try:
        if not args.check:
            game_closed()
        install(args.image or find_image(),args.remove,args.check)
    except (Exception,KeyboardInterrupt) as ex:
        print('HIBA:',str(ex) or 'A művelet megszakadt.')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
