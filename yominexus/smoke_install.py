"""Run from yominexus with python smoke_install.py on Linux with Docker Compose."""
import json, os, subprocess, tempfile, secrets, shutil
from pathlib import Path

def run(*args):
    subprocess.run(args, check=True)
root = Path(__file__).resolve().parent
probe = r"""
import os, subprocess, time, urllib.request, http.cookiejar, re, urllib.parse
from pathlib import Path
assert not Path('/data/settings.sqlite').exists()
proc = subprocess.Popen(['python', '-B', 'app.py'])
try:
    for i in range(50):
        try:
            urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=2)
            break
        except OSError:
            time.sleep(0.2)
    client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def get(url, data=None):
        return client.open('http://127.0.0.1:8080' + url, urllib.parse.urlencode(data).encode() if data else None, timeout=5).read().decode()

    def token(page):
        return re.search('name="csrf" value="([^"]+)"', page)[1]
    page = get('/auth/login')
    assert 'Sign in' in page
    page = get('/auth/login', dict(csrf=token(page), username='admin', password=Path('/run/secrets/admin_password').read_text()))
    assert 'ui_language' in page
    page = get('/admin/setup', dict(csrf=token(page), action='language', ui_language='fr'))
    assert 'Français' in page and 'Créer votre compte' in page
    import secrets
    pw = secrets.token_hex(20)
    page = get('/admin/setup', dict(csrf=token(page), action='admin_access', username='reader', password=pw, confirmation=pw))
    assert 'apply_title_language' in get('/admin/connections')
    assert 'initial_automation' in get('/admin/libraries')
    src = Path('/publication/mangas/test.cbz')
    with src.open('xb') as f:
        f.write(b'link-test')
    for name in ('lecture', 'webtoons'):
        target = Path('/publication') / name / src.name
        os.link(src, target)
        assert target.samefile(src)
        target.unlink()
    src.unlink()
    print('language, account, optional services, hardlinks OK')
finally:
    proc.terminate()
    proc.wait(timeout=10)
"""

def main():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        os.chdir(path)
        img = 'mm-fresh-test:' + secrets.token_hex(6)
        run('docker', 'build', '-q', '-t', img, root)
        for f in ('compose.yaml', 'compose.publication.yaml'):
            shutil.copyfile(root / f, path / f)
        Path('admin-password.txt').write_text(secrets.token_hex(24))
        Path('admin-password.txt').chmod(420)
        for n in ('mangas', 'lecture', 'webtoons'):
            folder = path / 'media' / n
            folder.mkdir(parents=True)
            folder.chmod(509)
        os.environ.update(MEDIA_ROOT=str(path / 'media'), MEDIA_GID=str(os.getgid()))
        project = 'mmfresh' + secrets.token_hex(5)
        Path('test.yaml').write_text(json.dumps({'services': {'yominexus': {'image': img, 'network_mode': 'none', 'ports': []}}}))
        cmd = ['docker', 'compose', '-p', project, '-f', 'compose.yaml', '-f', 'compose.publication.yaml', '-f', 'test.yaml']
        try:
            subprocess.run(cmd + ['run', '--rm', '-T', '--no-deps', '--entrypoint', 'python', 'yominexus', '-B', '-c', probe], check=True)
        finally:
            run(*cmd, 'down', '-v')
            run('docker', 'image', 'rm', img)
            os.chdir(root)
if __name__ == '__main__':
    main()
