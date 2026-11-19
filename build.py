#!/usr/bin/env python3
"""Build script for GAZAR KINGS Windows executable.

Creates a standalone Windows executable using PyInstaller.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path


def build_executable(
    output_dir: Path = Path("dist"),
    clean: bool = True,
    onefile: bool = False,
    icon: Path | None = None,
) -> int:
    """Build the Windows executable using PyInstaller."""
    project_root = Path(__file__).parent

    # Clean previous builds
    if clean:
        for path in [project_root / "build", project_root / "dist", project_root / "GAZAR KINGS.spec"]:
            if path.exists():
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink()
        print("Cleaned previous build artifacts")

    # Ensure output directory exists
    output_dir.mkdir(parents=True, exist_ok=True)

    # Prepare PyInstaller arguments
    args = [
        "pyinstaller",
        "--name=GAZAR KINGS",
        "--windowed",  # GUI application (no console)
        f"--distpath={output_dir}",
        f"--workpath={project_root / 'build'}",
        "--clean",
        "--noconfirm",
        # Data files
        f"--add-data={project_root / 'data'};data",
        f"--add-data={project_root / 'docs'};docs",
        f"--add-data={project_root / 'README.md'};.",
        # Hidden imports for all stdlib modules used
        "--hidden-import=tkinter",
        "--hidden-import=tkinter.ttk",
        "--hidden-import=tkinter.messagebox",
        "--hidden-import=tkinter.simpledialog",
        "--hidden-import=tkinter.filedialog",
        "--hidden-import=sqlite3",
        "--hidden-import=json",
        "--hidden-import=datetime",
        "--hidden-import=pathlib",
        "--hidden-import=threading",
        "--hidden-import=time",
        "--hidden-import=argparse",
        "--hidden-import=hashlib",
        "--hidden-import=urllib.request",
        "--hidden-import=urllib.parse",
        "--hidden-import=urllib.error",
        "--hidden-import=xml.etree.ElementTree",
        "--hidden-import=email.utils",
        "--hidden-import=re",
        "--hidden-import=math",
        "--hidden-import=argparse",
        "--hidden-import=collections",
        "--hidden-import=dataclasses",
        "--hidden-import=typing",
        "--hidden-import=contextlib",
        "--hidden-import=decimal",
        "--hidden-import=fractions",
        "--hidden-import=numbers",
        "--hidden-import=os",
        "--hidden-import=sys",
        "--hidden-import=stat",
        "--hidden-import=shutil",
        "--hidden-import=tempfile",
        "--hidden-import=subprocess",
        "--hidden-import=signal",
        "--hidden-import=csv",
        "--hidden-import=itertools",
        "--hidden-import=functools",
        "--hidden-import=operator",
        "--hidden-import=copy",
        "--hidden-import=pickle",
        "--hidden-import=shelve",
        "--hidden-import=dbm",
        "--hidden-import=gzip",
        "--hidden-import=bz2",
        "--hidden-import=lzma",
        "--hidden-import=zipfile",
        "--hidden-import=tarfile",
        "--hidden-import=hmac",
        "--hidden-import=secrets",
        "--hidden-import=uuid",
        "--hidden-import=base64",
        "--hidden-import=binascii",
        "--hidden-import=quopri",
        "--hidden-import=uu",
        "--hidden-import=html",
        "--hidden-import=html.parser",
        "--hidden-import=html.entities",
        "--hidden-import=xml",
        "--hidden-import=xml.dom",
        "--hidden-import=xml.sax",
        "--hidden-import=xml.parsers.expat",
        "--hidden-import=email",
        "--hidden-import=email.mime",
        "--hidden-import=email.parser",
        "--hidden-import=email.utils",
        # gazar modules
        "--hidden-import=gazar",
        "--hidden-import=gazar.authentication",
        "--hidden-import=gazar.demo_execution",
        "--hidden-import=gazar.demo_assessment",
        "--hidden-import=gazar.demo_runner",
        "--hidden-import=gazar.demo_lifecycle",
        "--hidden-import=gazar.demo_lifecycle_manager",
        "--hidden-import=gazar.demo_position_context",
        "--hidden-import=gazar.demo_certification",
        "--hidden-import=gazar.demo_trial_strategy",
        "--hidden-import=gazar.demo_trial_runner",
        "--hidden-import=gazar.orchestrator",
        "--hidden-import=gazar.pipeline",
        "--hidden-import=gazar.market_engine",
        "--hidden-import=gazar.structure_engine",
        "--hidden-import=gazar.candlestick_engine",
        "--hidden-import=gazar.session_engine",
        "--hidden-import=gazar.mtf_engine",
        "--hidden-import=gazar.strategy_detectors",
        "--hidden-import=gazar.strategy_coordination",
        "--hidden-import=gazar.scenario_engine",
        "--hidden-import=gazar.fusion_engine",
        "--hidden-import=gazar.entry_management",
        "--hidden-import=gazar.learning_engine",
        "--hidden-import=gazar.strategy_registry",
        "--hidden-import=gazar.strategy_integration",
        "--hidden-import=gazar.strategy_backtest",
        "--hidden-import=gazar.strategy_optimization",
        "--hidden-import=gazar.predictive_scenarios",
        "--hidden-import=gazar.adaptive_engine",
        "--hidden-import=gazar.execution_intelligence",
        "--hidden-import=gazar.execution_guard",
        "--hidden-import=gazar.event_providers",
        "--hidden-import=gazar.event_intelligence",
        "--hidden-import=gazar.historical_data",
        "--hidden-import=gazar.mt5_data",
        "--hidden-import=gazar.simulated_broker",
        "--hidden-import=gazar.portfolio_risk",
        "--hidden-import=gazar.dashboard",
        "--hidden-import=gazar.monitoring",
        "--hidden-import=gazar.trade_validation",
        "--hidden-import=argon2",
        "--hidden-import=argon2.low_level",
        "--hidden-import=argon2.exceptions",
        # Exclude unnecessary packages to reduce size
        "--exclude-module=matplotlib",
        "--exclude-module=pandas",
        "--exclude-module=scipy",
        "--exclude-module=sklearn",
        "--exclude-module=tensorflow",
        "--exclude-module=torch",
        "--exclude-module=jupyter",
        "--exclude-module=notebook",
        "--exclude-module=IPython",
        "--exclude-module=pytest",
        "--exclude-module=setuptools",
        "--exclude-module=pip",
        "--exclude-module=wheel",
        "--exclude-module=twisted",
        "--exclude-module=tornado",
        "--exclude-module=aiohttp",
        "--exclude-module=fastapi",
        "--exclude-module=starlette",
        "--exclude-module=uvicorn",
        "--exclude-module=gunicorn",
        "--exclude-module=celery",
        "--exclude-module=redis",
        "--exclude-module=psycopg2",
        "--exclude-module=pymongo",
        "--exclude-module=sqlalchemy",
        "--exclude-module=alembic",
        "--exclude-module=django",
        "--exclude-module=flask",
        "--exclude-module=bottle",
        "--exclude-module=PyQt5",
        "--exclude-module=PyQt6",
        "--exclude-module=PySide2",
        "--exclude-module=PySide6",
        "--exclude-module=wx",
        "--exclude-module=wxPython",
        "--exclude-module=kivy",
        "--exclude-module=pygame",
        "--exclude-module=pyglet",
        "--exclude-module=arcade",
    ]

    if onefile:
        args.append("--onefile")

    if icon and icon.exists():
        args.append(f"--icon={icon}")

    # Entry point
    args.append(str(project_root / "main.py"))

    print("Building executable with PyInstaller...")
    print(f"Command: {' '.join(args)}")

    try:
        result = subprocess.run(args, check=True, cwd=project_root)
        print(f"\nBuild successful! Executable in: {output_dir / 'GAZAR KINGS'}")
        return 0
    except subprocess.CalledProcessError as e:
        print(f"\nBuild failed with exit code: {e.returncode}")
        return e.returncode
    except FileNotFoundError:
        print("Error: PyInstaller not found. Install with: pip install pyinstaller")
        return 1


def install_dependencies() -> int:
    """Install build dependencies."""
    print("Installing build dependencies...")
    try:
        subprocess.run([sys.executable, "-m", "pip", "install", "pyinstaller>=6.0"], check=True)
        subprocess.run([sys.executable, "-m", "pip", "install", "-r", "requirements.txt"], check=True)
        subprocess.run([sys.executable, "-m", "pip", "install", "-r", "requirements-mt5.txt"], check=True)
        print("Dependencies installed successfully")
        return 0
    except subprocess.CalledProcessError as e:
        print(f"Failed to install dependencies: {e}")
        return e.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description="Build GAZAR KINGS Windows executable")
    parser.add_argument("--install-deps", action="store_true", help="Install build dependencies first")
    parser.add_argument("--clean", action="store_true", default=True, help="Clean previous builds (default: True)")
    parser.add_argument("--no-clean", action="store_false", dest="clean", help="Don't clean previous builds")
    parser.add_argument("--onefile", action="store_true", help="Create single-file executable (slower startup)")
    parser.add_argument("--output", type=Path, default=Path("dist"), help="Output directory")
    parser.add_argument("--icon", type=Path, help="Path to .ico file for executable icon")

    args = parser.parse_args()

    if args.install_deps:
        if install_dependencies() != 0:
            return 1

    return build_executable(
        output_dir=args.output,
        clean=args.clean,
        onefile=args.onefile,
        icon=args.icon,
    )


if __name__ == "__main__":
    raise SystemExit(main())