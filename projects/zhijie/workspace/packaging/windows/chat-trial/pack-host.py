"""Build a source-only organizer kit. Never package runtime data, installed tools or credentials."""
import argparse
from pathlib import Path
import subprocess
import zipfile

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parents[2]
KIT_FILES = (
    'Launch-Host.cmd', 'Setup-Host.ps1', 'Start-Chat.ps1', 'Share-Chat.ps1',
    'Join-Chat.cmd.template', 'ChatTrial.java', 'chat-check.py', 'README.md',
)
PROJECT_FILES = (
    '.mvn/wrapper/maven-wrapper.properties', 'mvnw.cmd', 'pom.xml', 'control-plane/pom.xml',
    'scripts/local-preview/CleanCmd.cs', 'ops/database/bootstrap-roles.sql', 'ops/database/grant-runtime.sql',
)
MAVEN_SHA256 = '4ec3f26fb1a692473aea0235c300bd20f0f9fe741947c82c1234cefd76ac3a3c'


def collect():
    files = {name: HERE / name for name in KIT_FILES}
    files.update({name: WORKSPACE / name for name in PROJECT_FILES})
    names = subprocess.check_output(['git', 'ls-files', '-z', '--', 'control-plane/src/main'], cwd=WORKSPACE)
    for name in names.decode().split('\0'):
        if not name:
            continue
        path = WORKSPACE / name
        if path.suffix not in {'.java', '.html', '.js', '.sql', '.xml', '.yml'}:
            raise ValueError(f'Unreviewed file type in control plane: {name}')
        files[name] = path
    if 'control-plane/src/main/resources/application.yml' not in files:
        raise ValueError('Missing control plane source')
    for name, path in sorted(files.items()):
        if path.is_symlink() or not path.resolve(strict=True).is_relative_to(WORKSPACE):
            raise ValueError(f'Unexpected file location: {name}')
        data = path.read_bytes()
        if name.endswith('.properties'):
            if b'/apache-maven/3.9.9/apache-maven-3.9.9-bin.zip' not in data or b'distributionSha256Sum=' in data:
                raise ValueError('Review Maven wrapper version and checksum')
            data = data.rstrip() + f'\ndistributionSha256Sum={MAVEN_SHA256}\n'.encode()
        if name.endswith(('.cmd', '.cmd.template', '.ps1')):
            data = data.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
        yield name, data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    output = parser.parse_args().output
    entries = dict(collect())
    with zipfile.ZipFile(output, 'x') as archive:
        for name, data in entries.items():
            archive.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(output) as archive:
        if archive.namelist() != list(entries) or any(archive.read(n) != data for n, data in entries.items()):
            raise ValueError('Source archive differs from the selected inputs')
    print(f'Checked {len(entries)} files in {output.name}')


if __name__ == '__main__':
    main()
