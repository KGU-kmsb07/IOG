"""Install missing IOG dependencies into this Python, then verify real imports."""
import argparse
import importlib.metadata
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    from packaging.requirements import Requirement
except ImportError:
    try:
        from pip._vendor.packaging.requirements import Requirement
    except ImportError:
        import re as _re
        class _Specifier:
            def contains(self, version, prereleases=True):
                return version is not None
        class Requirement:
            def __init__(self, spec):
                self.name = _re.split(r'[\[><=!~;\s]', spec.strip(), maxsplit=1)[0]
                self.specifier = _Specifier()

GROUPS = {
    'core': ['numpy>=1.26.4,<3', 'pandas>=2,<4', 'scipy>=1.11,<2', 'lightgbm>=4,<5', 'exchange-calendars>=4.5,<5'],
    'market': ['yfinance>=0.2.38,<2'],
    'chronos': ['torch>=2.2,<3', 'chronos-forecasting==2.3.2', 'transformers>=4.41,<6',
                'accelerate>=1.1,<2', 'einops>=0.7,<1'],
    # Existing adapter runs xreg on CPU; avoid the optional jax[cuda] installation.
    'timesfm': ['torch>=2.2,<3', 'timesfm[torch]==3.0.2',
                'jax>=0.4.30,<=0.12.0.1', 'jaxlib>=0.4.30,<=0.12.0.1',
                'scikit-learn>=1.4,<2', 'huggingface-hub>=0.28,<3', 'safetensors>=0.5.3,<1'],
}

_RUNTIME_LIBRARIES = {}


def configure_runtime():
    """Use GNU MKL threading with Linux Torch/libgomp, including spawned workers."""
    previous = os.environ.get('MKL_THREADING_LAYER')
    if sys.platform.startswith('linux') and (not previous or previous.upper() == 'INTEL'):
        os.environ['MKL_THREADING_LAYER'] = 'GNU'
    errors = []
    # Load the current Conda C++ runtime before Torch CUDA loads the older system
    # libstdc++. Otherwise SciPy/Chronos can fail with CXXABI_1.3.15 not found.
    if sys.platform.startswith('linux') and (Path(sys.prefix)/'conda-meta').is_dir():
        import ctypes
        for name in ('libgcc_s.so.1', 'libstdc++.so.6'):
            library = Path(sys.prefix)/'lib'/name
            if library.is_file() and str(library) not in _RUNTIME_LIBRARIES:
                try: _RUNTIME_LIBRARIES[str(library)] = ctypes.CDLL(str(library), mode=ctypes.RTLD_GLOBAL)
                except OSError as exc: errors.append(str(exc))
    return {'MKL_THREADING_LAYER': os.environ.get('MKL_THREADING_LAYER'),
            'changed': previous != os.environ.get('MKL_THREADING_LAYER'),
            'conda_runtime_libraries': list(_RUNTIME_LIBRARIES), 'errors': errors}


def requirements(group=None):
    return list(dict.fromkeys(spec for name, specs in GROUPS.items()
                              if group is None or name == group for spec in specs))


def dependency_status(spec):
    req = Requirement(spec)
    try: version = importlib.metadata.version(req.name)
    except importlib.metadata.PackageNotFoundError: version = None
    return {'name': req.name, 'requirement': spec, 'version': version,
            'compatible': version is not None and req.specifier.contains(version, prereleases=True)}


def inspect():
    runtime = configure_runtime()
    packages = {}
    for name in dict.fromkeys(Requirement(spec).name for spec in requirements()):
        try: packages[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError: packages[name] = None
    compute = {'device': 'cpu', 'cuda_available': False}
    try:
        import torch
        compute['cuda_available'] = bool(torch.cuda.is_available())
        if compute['cuda_available']:
            compute.update(device='cuda', gpu=torch.cuda.get_device_name(0))
    except (ImportError, RuntimeError, OSError) as exc:
        compute['detection_error'] = str(exc)
    return {'python': sys.version, 'executable': sys.executable, 'packages': packages, 'compute': compute,
            'runtime': runtime,
            'core_without_optional_packages': 'stdlib CLI, baselines, scheduling, inventory and simulation work; calendar scenario-only'}


IMPORT_CHECKS = {
    'scipy': 'from scipy.optimize import milp, differential_evolution',
    'exchange-calendars': 'import exchange_calendars',
    'scikit-learn': 'import sklearn',
    'huggingface-hub': 'import huggingface_hub',
    'chronos-forecasting': 'from chronos import Chronos2Pipeline',
    'timesfm': ('from timesfm import TimesFM_2p5_200M_torch, ForecastConfig; '
                'assert callable(TimesFM_2p5_200M_torch.forecast_with_covariates)'),
    'jax': "import jax; assert jax.devices('cpu')",
}


def verify_imports(specs):
    results = []
    for name in dict.fromkeys(Requirement(spec).name for spec in specs):
        code = IMPORT_CHECKS.get(name, 'import '+name.replace('-', '_'))
        # NumPy first also avoids mkl-service's INTEL/libgomp import-order conflict.
        code = 'from Lib_installer import configure_runtime; configure_runtime(); import numpy; '+code
        try:
            run = subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).resolve().parent,
                                 capture_output=True, text=True, timeout=120)
            result = {'name': name, 'success': run.returncode == 0,
                      'returncode': run.returncode, 'error': run.stderr.strip() if run.returncode else None}
        except (OSError, subprocess.TimeoutExpired) as exc:
            result = {'name': name, 'success': False, 'error': str(exc)}
        print(('IMPORT OK   ' if result['success'] else 'IMPORT FAIL ')+name, flush=True)
        if result.get('error'): print(result['error'], flush=True)
        results.append(result)
    return results


def install_missing(specs):
    statuses = [dependency_status(spec) for spec in specs]
    missing = [item['requirement'] for item in statuses if not item['compatible']]
    for item in statuses:
        print(('KEEP ' if item['compatible'] else 'NEED ')+item['name']+' '+str(item['version'])+
              ' ('+item['requirement']+')', flush=True)
    if not missing: return 0
    replacing = {Requirement(spec).name.lower().replace('_', '-') for spec in missing}
    # Freeze installed distributions, especially CUDA Torch and its NVIDIA runtime.
    # On an incompatible constraint, report the conflict instead of upgrading others.
    with tempfile.TemporaryDirectory(prefix='iog_dependencies_') as folder:
        constraints = Path(folder)/'constraints.txt'
        names = {d.metadata['Name'].lower().replace('_', '-') for d in importlib.metadata.distributions()
                 if d.metadata.get('Name')}
        # Conda/pip can leave duplicate dist-info directories. Freeze the effective
        # version once, rather than imposing two contradictory versions of one name.
        constraints.write_text('\n'.join(name+'=='+importlib.metadata.version(name)
            for name in sorted(names-replacing))+'\n')
        command = [sys.executable, '-m', 'pip', 'install', '--upgrade-strategy', 'only-if-needed',
                   '--constraint', str(constraints), *missing]
        print('현재 Python에 필요한 항목만 설치: '+shlex.join(command), flush=True)
        try: code = subprocess.run(command, check=False).returncode
        except OSError as exc:
            print('설치 실행 실패: '+str(exc)); code = 1
    if code:
        print('설치 실패: 위 pip 오류를 확인하십시오. 기존 호환 패키지/CUDA는 자동 교체하지 않습니다.')
        print('pip 확인: '+shlex.join([sys.executable, '-m', 'pip', '--version']))
        print('설치 재시도 대상: '+shlex.join([sys.executable, '-m', 'pip', 'install', *missing]))
        print('pip이 없다면: '+shlex.join([sys.executable, '-m', 'ensurepip']))
    return code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install', choices=GROUPS, help='선택한 그룹만 설치·검증; 기본은 전체')
    parser.add_argument('--check', action='store_true', help='설치 없이 현재 환경·실제 import만 검증')
    args = parser.parse_args()
    configure_runtime()
    print('설치·검증 Python: '+sys.executable, flush=True)
    print('Python '+sys.version.split()[0]+' / CONDA_PREFIX='+str(os.environ.get('CONDA_PREFIX')), flush=True)
    specs = requirements(args.install)
    installed = 0 if args.check else install_missing(specs)
    imports = verify_imports(specs)
    compatible = all(dependency_status(spec)['compatible'] for spec in specs)
    print(json.dumps({'environment': inspect(), 'imports': imports,
                      'versions_compatible': compatible, 'install_exit_code': installed}, ensure_ascii=False, indent=2))
    return 0 if installed == 0 and compatible and all(r['success'] for r in imports) else 1


if __name__ == '__main__':
    raise SystemExit(main())
