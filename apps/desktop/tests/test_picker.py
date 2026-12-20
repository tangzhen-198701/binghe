import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from PIL import Image

class PickerTests(unittest.TestCase):
    def test_real_mouse_events(self):
        with tempfile.TemporaryDirectory() as d:
            source=Path(d)/'input.png'
            result=Path(d)/'result.json'
            Image.new('RGB',(100,100),'white').save(source)
            picker=Path(__file__).resolve().parents[1]/'capture_picker.py'
            p=subprocess.run([sys.executable,str(picker),str(source),str(result),'test','--simulate'],capture_output=True,timeout=15)
            self.assertEqual(p.returncode,0,p.stderr.decode(errors='replace'))
            self.assertEqual(result.read_text(),'[10, 10, 30, 30]')
