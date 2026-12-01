import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

plugin_directory = Path(__file__).resolve().parent
manifest_path = plugin_directory / "manifest.json"
manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
plugin_id = manifest["id"]
download_directory = plugin_directory.parents[1] / "apps/web/public/downloads"
archive_name = f"{plugin_id}-v{manifest['version']}.zip"

download_directory.mkdir(parents=True, exist_ok=True)
with TemporaryDirectory(dir=download_directory) as temporary_directory:
    archive_path = Path(temporary_directory) / archive_name
    with ZipFile(archive_path, "w") as archive:
        for source_file in (manifest_path, plugin_directory / "main.js"):
            entry = ZipInfo(f"{plugin_id}/{source_file.name}")
            archive.writestr(entry, source_file.read_bytes(), compress_type=ZIP_DEFLATED)
    archive_path.replace(download_directory / archive_name)
