"""For every test.

PowerShell 7 gives its own module folders to every program that it starts, in PSModulePath. Windows
PowerShell 5.1 started by such a program finds PowerShell 7's modules first and cannot load them:
Get-FileHash is then "not recognized". Without the variable, each PowerShell uses its own folders.
"""

import os

os.environ.pop("PSModulePath", None)
