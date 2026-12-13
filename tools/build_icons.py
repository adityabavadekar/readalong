"""Build readalong/fonts/icons.ttf: the Material Symbols the panel uses, nothing else.

    uv run --with fonttools tools/build_icons.py [MaterialSymbolsOutlined[...].ttf]

Without a path, the official variable font is downloaded from google/material-design-icons.
Run it again after adding an icon codepoint to readalong/daemon.py.
"""

import re
import sys
import tempfile
import urllib.request
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

ROOT = Path(__file__).resolve().parent.parent
URL = (
    "https://github.com/google/material-design-icons/raw/master/variablefont/"
    "MaterialSymbolsOutlined%5BFILL,GRAD,opsz,wght%5D.ttf"
)
FAMILY = "Readalong Symbols"  # never clashes with an installed Material Symbols

src = Path(sys.argv[1]) if len(sys.argv) > 1 else None
if src is None:
    src = Path(tempfile.mkdtemp()) / "MaterialSymbolsOutlined.ttf"
    urllib.request.urlretrieve(URL, src)

codepoints = sorted(
    {int(c, 16) for c in re.findall(r"\\u([0-9a-fA-F]{4})", (ROOT / "readalong/daemon.py").read_text())}
)
font = instantiateVariableFont(TTFont(src), {"FILL": 0, "GRAD": 0, "opsz": 24, "wght": 400})
opts = subset.Options()
opts.layout_features = []
opts.name_IDs = [0, 1, 2, 3, 4, 5, 6, 13, 14]
sub = subset.Subsetter(opts)
sub.populate(unicodes=codepoints)
sub.subset(font)
for rec in font["name"].names:
    if rec.nameID in (1, 4, 16):
        rec.string = FAMILY
    elif rec.nameID == 6:
        rec.string = FAMILY.replace(" ", "")
out = ROOT / "readalong/fonts/icons.ttf"
font.save(out)
print(f"{out.relative_to(ROOT)}: {len(codepoints)} icons, {out.stat().st_size / 1024:.1f} KB")
