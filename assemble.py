from pathlib import Path
from zipfile import ZipFile, ZIP_STORED
base = Path(__file__).resolve().parent / "build"
with ZipFile(base/"resources.apk") as source, ZipFile(base/"unsigned.apk","w") as result:
    for item in source.infolist():
        result.writestr(item,source.read(item))
    result.write(base/"dex"/"classes.dex","classes.dex",compress_type=ZIP_STORED)
