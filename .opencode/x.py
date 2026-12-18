import subprocess
import urllib.request

html = urllib.request.urlopen("http://localhost:8000/", timeout=20).read().decode()
print("index snippet:", html[:200].replace("\n", " "))

# Find the JS bundle referenced and grep it for the new string.
import re

match = re.search(r'src="(/assets/[^"]+\.js)"', html)
print("bundle:", match.group(1) if match else "NONE")
if match:
    js = urllib.request.urlopen("http://localhost:8000" + match.group(1), timeout=20).read().decode(errors="replace")
    for needle in ["Saved plan vs your what-if", "Your what-if", "whatif-timeline"]:
        print(needle, "->", "FOUND" if needle in js else "missing")