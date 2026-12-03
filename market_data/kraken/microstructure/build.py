from pathlib import Path
import base64,hashlib,io,tarfile,textwrap
p=Path.cwd()
names=('collect.py','install-vps.sh','replay_full.py','neo-kraken-micro.service','README.md')
out=io.BytesIO()
with tarfile.open(fileobj=out,mode='w:gz') as t:
    for name in names:
        b=(p/name).read_bytes()
        m=tarfile.TarInfo(name)
        m.size=len(b);m.mode=0o600
        t.addfile(m,io.BytesIO(b))
b=out.getvalue()
(p/'neo-kraken-micro-vps.tar.gz').write_bytes(b)
digest=hashlib.sha256(b).hexdigest()
check='test "$(shasum -a 256 "$tmp/package.tgz" | awk '+chr(39)+'{print $1}'+chr(39)+')" = '+digest
with (p/'Installer-Collecteur-Kraken-L2.command').open('w') as f:
    f.write((p/'mac-template.sh').read_text().replace('__NEO_PACKAGE__','\n'.join(textwrap.wrap(base64.b64encode(b).decode(),76))).replace('CHECKSUM_INSTALLED_PAYLOAD',check))
(p/'Installer-Collecteur-Kraken-L2.command').chmod(0o700)
