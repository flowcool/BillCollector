"""Test a local BD image without network or live mounts.

Qualification boundary: synthetic fixtures inject credentials/TOTP and test
consumers. This does not qualify the daemon's real vault preflight/transport,
provider selectors, Infra consume mounts or Paperless permissions/readback.
See doc/INFRA_RUNTIME_CONTRACT.md for daemon-path proof and the handoff template.
"""
import argparse
import hashlib
import importlib.util
from importlib.metadata import distribution
import json
import os
import shutil
import subprocess
from pathlib import Path

BOOTSTRAP = r'''
import hashlib, json, os, shutil, sys, tempfile
from pathlib import Path
sys.path.insert(0, '/apps')
root = Path(tempfile.mkdtemp(prefix='bd-image-proof-'))
# Configure isolation BEFORE importing modules that capture environment paths.
for name, relative in {'BC_DATA_DIR':'data', 'BC_DB_DIR':'db', 'BC_DB_FILE':'db/proof.db',
                       'BC_LOG_DIR':'logs', 'BC_PROFILE_ROOT':'profiles',
                       'BC_DOWNLOAD_DIR':'downloads', 'HOME':'home'}.items():
    os.environ[name] = str(root/relative)
from billcollector import bourse_direct, config, downloads, notice, runner
import pypdf
assert os.getuid() == 1003 and os.getgid() == 1000
pins = Path('/apps/requirements.txt').read_text().splitlines()
# Compare the same PDF bytes with both parsers before changing this version.
if pypdf.__version__ != '7.3.1' or f'pypdf=={pypdf.__version__}' not in pins:
    raise RuntimeError(f'Unqualified pdf-graph-v1 parser or missing pin: {pypdf.__version__}')
shutil.copytree('/checks/tests', root/'tests')
shutil.copytree('/apps/recipes_playwright', root/'apps/recipes_playwright')
# Stub runner subprocesses resolve packaged modules through the fixture layout.
(root/'apps/billcollector').symlink_to('/apps/billcollector', target_is_directory=True)
hashes = {name: hashlib.sha256((Path('/apps')/name).read_bytes()).hexdigest()
          for name in ('requirements.txt', 'billcollector/archives.py', 'billcollector/collection.py',
                       'billcollector/db.py', 'billcollector/downloads.py',
                       'billcollector/runner.py', 'billcollector/notify.py',
                       'billcollector/orchestrator.py', 'billcollector/bourse_direct.py', 'billcollector/bourse_direct_boundary.py',
                       'billcollector/throttle.py', 'billcollector/notice.py', 'billcollector/bourse_direct_statements.py',
                       'recipes_playwright/recipe-pw-schema.yaml')}
print(json.dumps({'packaged_source_sha256':hashes, 'uid':os.getuid(),
                  'gid':os.getgid(), 'pypdf':pypdf.__version__}), flush=True)
os.environ['PLAYWRIGHT_BROWSERS_PATH'] = '/apps/browser'
os.environ['PYTEST_DISABLE_PLUGIN_AUTOLOAD'] = '1'
os.environ['BILLCOLLECTOR_BROWSER_TESTS'] = '1'
sys.path.insert(0, '/test-deps')
import pytest
if sys.argv[1:]:
    sys.exit(pytest.main([str(root/'tests/test_bourse_direct.py'), '-q', '-k', sys.argv[1]]))
code = pytest.main([str(root/'tests/test_bc_login.py'),
                    str(root/'tests/test_bourse_direct.py'),
                    str(root/'tests/test_bc_bourse_direct_boundary.py'),
                    str(root/'tests/test_notice_identity.py'),
                    str(root/'tests/test_throttle.py'),
                    str(root/'tests/test_bc_archives.py'),
                    str(root/'tests/test_bc_incremental.py'),
                    str(root/'tests/test_bc_unpack_compat.py'),
                    str(root/'tests/test_bc_fork_sync.py'),
                    str(root/'tests/test_bc_collection.py'),
                    str(root/'tests/test_bc_db.py'),
                    str(root/'tests/test_bc_downloads.py'),
                    str(root/'tests/test_bc_downloads_recovery.py'),
                    str(root/'tests/test_bc_runner.py'),
                    str(root/'tests/test_bc_notify.py'),
                    str(root/'tests/test_bc_orchestrator.py'), '-p', 'pytest_asyncio.plugin',
                    '-o', 'asyncio_mode=auto',
                    '-o', 'asyncio_default_fixture_loop_scope=function', '-q',
                    '--basetemp', str(root/'pytest-proof')])
if code:
    sys.exit(code)
# Reuse the selected engine's non-root, sandbox, headed, UI and legacy checks.
import subprocess
sys.exit(subprocess.run([sys.executable, '/checks/tests/check_image_runtime.py']).returncode)
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', required=True)
    parser.add_argument('--engine', type=Path, required=True)
    parser.add_argument('--proof-dir', type=Path, required=True)
    parser.add_argument('--container-name', required=True)
    parser.add_argument('--recipe', type=Path, help='Exact public catalog recipe for paired image qualification')
    focused = parser.add_mutually_exclusive_group()
    focused.add_argument('--login-recovery-only', dest='test_filter', action='store_const',
                         const='test_login_recovery_requires_explicit_clear_before_another_submission',
                         help='Run the packaged login recovery regression and remove its container')
    focused.add_argument('--test-filter', help='Run matching Bourse Direct tests in a disposable container')
    args = parser.parse_args()
    os.umask(0o077)
    root = args.proof_dir.absolute()
    root.mkdir(parents=True, exist_ok=False)
    # The image has runtime dependencies. Add only the test runner's pure Python
    # packages, so host compiled dependencies cannot shadow the image runtime.
    deps = root/'test-deps'
    deps.mkdir(mode=0o755)
    deps.chmod(0o755)
    for name in ('pytest', '_pytest', 'pluggy', 'iniconfig', 'packaging', 'py', 'pytest_asyncio'):
        origin = Path(importlib.util.find_spec(name).origin)
        if origin.name == '__init__.py':
            shutil.copytree(origin.parent, deps/name)
        else:
            shutil.copy2(origin, deps/origin.name)
    # pytest-asyncio resolves its version through installed package metadata.
    package = distribution('pytest-asyncio')
    metadata = next(path.parent for path in package.files
                    if path.name == 'METADATA' and path.parent.name.endswith('.dist-info'))
    source = Path(package.locate_file(metadata))
    shutil.copytree(source, deps / source.name)
    for path in deps.rglob('*'):
        path.chmod(0o755 if path.is_dir() else 0o644)
    root.chmod(0o755)
    engine = args.engine.absolute()
    revision = subprocess.run(['git', '-C', str(engine), 'rev-parse', 'HEAD'],
                              check=True, capture_output=True, text=True).stdout.strip()
    image = json.loads(subprocess.run(['docker', 'image', 'inspect', args.image], check=True,
                                     capture_output=True, text=True).stdout)[0]
    if image['Config']['Labels']['org.opencontainers.image.revision'] != revision:
        raise ValueError('Image revision differs from the selected engine')
    # The orchestration fixtures expect PID 1 to reap terminated grandchildren.
    command = ['docker', 'create', '--init', '--name', args.container_name, '-i', '--user', '1003:1000',
               '--network', 'none', '--shm-size', '256m',
               '--security-opt', f'seccomp={engine}/docker/chromium-seccomp.json',
               '--mount', f'type=bind,src={engine}/tests,dst=/checks/tests,readonly',
               '--mount', f'type=bind,src={deps},dst=/test-deps,readonly',
               '--entrypoint', 'python3', image['Id'], '-']
    recipe_hash = None
    if args.recipe is not None:
        recipe = args.recipe.resolve(strict=True)
        recipe_hash = hashlib.sha256(recipe.read_bytes()).hexdigest()
        command[-2:-2] = ['--mount', f'type=bind,src={recipe},dst=/catalog-recipe.yaml,readonly',
                         '--env', 'BC_TEST_BOURSE_DIRECT_RECIPE=/catalog-recipe.yaml']
    container_retained = args.test_filter is None
    cidfile = root/'container.id'
    if container_retained:
        container = subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()
        command = ['docker', 'start', '-ai', container]
    else:
        command[1:2] = ['run', '--rm', '--pull', 'never', '--cidfile', str(cidfile)]
        command.append(args.test_filter)
        command = ['timeout', '--kill-after=15s', '120s', *command]
    (root/'bootstrap.py').write_text(BOOTSTRAP)
    with (root/'container.log').open('w') as log:
        result = subprocess.run(command, check=False, input=BOOTSTRAP, text=True,
                                stdout=log, stderr=subprocess.STDOUT)
    if container_retained:
        state = json.loads(subprocess.run(['docker', 'inspect', container], check=True,
                                         capture_output=True, text=True).stdout)[0]
        image_id = state['Image']
        exit_code = state['State']['ExitCode']
        network = state['HostConfig']['NetworkMode']
    else:
        container = cidfile.read_text().strip() if cidfile.exists() else None
        image_id, exit_code, network = image['Id'], result.returncode, 'none'
        if container:
            survivors = subprocess.check_output(['docker', 'ps', '-a', '--filter', f'id={container}',
                                                 '--format', '{{.ID}}'], text=True).splitlines()
            if survivors:
                subprocess.run(['docker', 'stop', '--time', '5', container], check=True, timeout=15)
                raise RuntimeError('The disposable qualification container did not exit')
    hashes = {name: hashlib.sha256((engine/'apps'/name).read_bytes()).hexdigest()
              for name in ('requirements.txt', 'billcollector/archives.py', 'billcollector/collection.py',
                       'billcollector/db.py', 'billcollector/downloads.py',
                       'billcollector/runner.py', 'billcollector/notify.py',
                       'billcollector/orchestrator.py', 'billcollector/bourse_direct.py', 'billcollector/bourse_direct_boundary.py',
                           'billcollector/throttle.py', 'billcollector/notice.py', 'billcollector/bourse_direct_statements.py',
                               'recipes_playwright/recipe-pw-schema.yaml')}
    log_text = (root/'container.log').read_text()
    packaged = next((json.loads(line)['packaged_source_sha256'] for line in log_text.splitlines()
                     if line.startswith('{"packaged_source_sha256"')), None)
    proof = {'image_id': image_id, 'engine_revision': revision, 'container_id': container,
             'exit_code': exit_code, 'start_exit_code': result.returncode,
             'packaged_source_matches_checkout': packaged == hashes,
             'network': network, 'container_retained': container_retained,
             'catalog_recipe_sha256': recipe_hash, 'test_filter': args.test_filter}
    (root/'result.json').write_text(json.dumps(proof, indent=2))
    print(json.dumps(proof))
    if result.returncode or proof['exit_code'] or packaged != hashes:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
