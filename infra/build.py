"""Build the two Lambda zips Terraform deploys (run before `terraform apply`):

    build/layer.zip  third-party packages (anthropic with Bedrock support) for Linux x86_64, Python 3.12
    build/app.zip    the video_learning package

    python infra/build.py

Works on Windows, macOS and Linux: pip downloads Linux wheels (--platform), nothing is compiled.
"""
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILD = HERE / "build"
LAYER_REQUIREMENTS = ["anthropic[bedrock]>=2.0"]  # boto3/botocore come with the Lambda runtime


def zip_dir(src: Path, dest: Path, prefix: str = "") -> None:
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(src.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".pyc":
                info = zipfile.ZipInfo(prefix + f.relative_to(src).as_posix(), date_time=(2020, 1, 1, 0, 0, 0))
                info.external_attr = 0o644 << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, f.read_bytes())  # fixed timestamps: same input, same zip, no needless redeploys


def main() -> None:
    BUILD.mkdir(exist_ok=True)
    stage = BUILD / "layer"
    shutil.rmtree(stage, ignore_errors=True)
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--target", str(stage / "python"),
                    "--platform", "manylinux2014_x86_64", "--implementation", "cp", "--python-version", "3.12",
                    "--only-binary=:all:", "--upgrade", *LAYER_REQUIREMENTS], check=True)
    for junk in stage.rglob("*"):
        if junk.is_dir() and (junk.name in ("boto3", "botocore", "s3transfer") or junk.name.startswith(("boto3-", "botocore-", "s3transfer-"))):
            shutil.rmtree(junk, ignore_errors=True)  # use the runtime's copies; keeps the layer small
    zip_dir(stage, BUILD / "layer.zip")
    zip_dir(ROOT / "video_learning", BUILD / "app.zip", "video_learning/")
    for name in ("layer.zip", "app.zip"):
        print(f"{name}: {(BUILD / name).stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
