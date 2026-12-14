# Contributing

[Home](../README.md) · [Technical notes](TECHNICAL.md) · [Issues](https://github.com/RedboneLabs/B2S-to-Nixie-Builder/issues)

## Report a problem

Start with the [troubleshooting guide](TROUBLESHOOTING.md). If you can reproduce the problem, open an issue with the following details.

- Builder version, Windows version and display scaling. Include Python and Pillow versions for startup or image problems.
- The shortest sequence of steps, what you expected and what happened. Paste the exact error after removing private paths.
- For detection issues, include image dimensions, expected and detected rectangles, and the batch reason if available.
- For playback issues, include the VPX build, renderer, PinMAME display ID and dot dimensions. Mention whether the exported PNG looks correct on its own.

Use a synthetic example where possible. Keep ROMs, commercial images, backglasses, table files, personal configurations and credentials out of public issues and pull requests. Check screenshots for usernames and paths.

## Suggest an improvement

Describe a real workflow and the step you would like to simplify. Include an example of how you would use the change. For a larger proposal, open an issue first so we can discuss scope.

## Run tests

Use a Windows desktop session with Python 3, Tkinter and Pillow. From a checkout of the repository, run these commands in PowerShell.

```powershell
py -3 -m pip install Pillow
py -3 -B -m unittest -v test_builder test_batch
```

The GUI tests create real Tk windows and exercise focus and keyboard events. A desktop is required. Tests create temporary directories under the checkout, so it must be writable. No VPX process is launched.

The default suite uses synthetic fixtures. Two optional tests skip unless `NIXIE_TEST_TABLES` points to a local Tables directory containing the expected examples. The exact names appear in [test_builder.py](../test_builder.py) and [test_batch.py](../test_batch.py). If you have authorized copies, set the variable for the current PowerShell session and rerun the suite.

```powershell
$env:NIXIE_TEST_TABLES = 'D:\Pinball\Tables'
py -3 -B -m unittest -v test_builder test_batch
Remove-Item Env:NIXIE_TEST_TABLES
```

The optional checks read the originals and compare their hashes. Generation targets temporary locations. Do not commit your sample files. Automated checks cover the editor, scan and output behavior. They do not verify gameplay.

## Submit a change

1. Fork the repository and create a short-lived branch from `main`.
2. Make one focused change. Keep the single-file application and read-only backglass workflow intact.
3. Add or adjust a small regression test where useful. Update the relevant documentation for user-visible changes.
4. Run the tests and inspect the diff for private paths and generated files.
5. Open a pull request describing the change, checks performed and any untested behavior.

Contribute only material you can provide under the [MIT License](../LICENSE). The downloadable package contains just the Python file, Windows launcher and short text README. Documentation, tests and local builds stay outside that ZIP.
