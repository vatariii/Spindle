# Building, checking and rolling back a Spindle package

Everything Spindle ships is built by one script, `tools/build_candidate.py`: a release, the main
branch's preview and the Stage 3 check in CI. This page is the runbook for it.

**State of this page, 26 December 2026:** the zip and the installer have been built on a development PC.
The zip was inspected and started there. The installer was compiled there with Inno Setup 6.7.4 but not
run: installing, repairing, upgrading, stopping an upgrade and uninstalling were tried by the CI job
described below, on its throwaway machine, with an installer built there. No package had been signed or
published by that date. Version 1.0.0 is released unsigned, by the owner's decision. The results for
one exact package belong in its evidence, not here.

## Build

From a checkout of the commit to package, in PowerShell:

```powershell
# Once: the exact versions a package is built with (64-bit Python 3.12)
.venv\Scripts\python -m pip install -r packaging\build-lock.txt

.venv\Scripts\python tools\build_candidate.py <new folder> --version 1.0.0 --require-installer
```

`--version` must be the version in `spindle/__init__.py` of that commit. For a release, commit
`1.0.0` there first, then build; the commit's hash is baked into the build, never into the source.
`--commit` packages another commit than `HEAD`. Without Inno Setup, leave out `--require-installer`
and only the zip is built; `--iscc` names `ISCC.exe` when it is somewhere unusual.

The new folder holds:

| File | What it is |
| :-- | :-- |
| `Spindle\` | the packaged files, unpacked. The zip and the installer hold exactly these |
| `Spindle-v1.0.0-Windows-x64.zip` | the portable package |
| `Spindle-v1.0.0-Setup-x64.exe` | the installer, when Inno Setup was found |
| `Spindle-v1.0.0-build-manifest.json` | commit, toolchain, locked versions, commands, SHA-256 of every file |
| `SHA256SUMS.txt` | SHA-256 of the three files above, written last |

What it does, in order: resolves the full 40-character commit; takes `git archive` of it into a new
folder and checks every file against the commit; writes `spindle/_build.py` into that copy only;
runs PyInstaller once; adds the notices and licence texts; inspects the result; packs the zip and
the installer; checks the zip against the inspected files; writes the manifest and the checksums.

It stops, and leaves no output folder, when:

- the output folder exists, or the commit is unknown;
- the version given, the version in the commit and the version format do not agree;
- a shipped file has uncommitted changes, or the build script differs from the commit's own;
- an installed library differs from `packaging/build-lock.txt`, or something bundled is not in it;
- a file came from another program on the machine;
- a required file or module is missing (the UI Automation DLL, Qt's platform, media and image
  plugins, brand assets, notices, every module of the app), or the program file lacks the
  segment heap setting, the version or the commit;
- the package holds test or development code, a database, a log, a key, anything that looks like a
  credential, or a folder of the build machine or anybody's home folder.

With the same commit and the same installed versions, two builds on the same machine give the same
zip, byte for byte. Another machine may differ (another Python 3.12 patch release, for example);
the manifest says what was used.

## Which build is this?

- **About** shows the version and `Build <full commit>`. Running from source shows
  `Development build, run from source`.
- The **support bundle** has the same in `app.version` and `app.build` (`development` from source).
- Without starting Spindle: `(Get-Item Spindle.exe).VersionInfo | Format-List ProductVersion, Comments`

## Check a copy

```powershell
Get-FileHash -Algorithm SHA256 Spindle-v1.0.0-Windows-x64.zip       # compare with SHA256SUMS.txt
python tools\package_check.py "$env:LOCALAPPDATA\Programs\Spindle" --manifest Spindle-v1.0.0-build-manifest.json
```

The second works on the zip, an extracted folder or an installed Spindle, and lists every file that
is changed, missing or extra.

## Try the packaged program

```powershell
python tools\package_smoke.py <folder>\Spindle-v1.0.0-Windows-x64.zip <new folder>
```

This starts the packaged `Spindle.exe` on a Windows desktop of its own, with throwaway profiles, and
writes `smoke.json`: the zip's SHA-256, the commit the program names, every check and the verdict.

- **Quit every Spindle first.** All copies of a signed-in user share one pipe for "come forward", so
  the smoke refuses to start while any version is open. Do not open one while it runs.
- It fails for any window but Spindle's own (the crash dialog, a message box, Windows' error box), for
  a non-zero exit code, and when a second start does not bring the first window, minimised before, back.
- Spindle has no log file. The smoke catches the program's error output instead, and first shows, with
  a blocklist that cannot be read, that a logged line does arrive there.
- `PASS` and exit code 0 mean that it finished and every check held. A run that broke off says
  `INCOMPLETE`.

## The long runs and the upgrade check

`tools\stage3_soak.py`, `tools\spotify_soak.py` and `tools\stage3_migration.py` run the source tree, not the
package. Each result names the commit and lists changed files. With a changed, new or ignored file
under `spindle/` or in `app.py`, at the start or at the end, the best verdict is `CHANGED TREE` (exit code
4), never a pass. Edited tools, and a commit made meanwhile that leaves the app alone, are named but do not
change the verdict. Run them from a clean checkout of the candidate.

- **Interface lateness** is timed with `time.perf_counter`. Runs before 23 December 2026 used
  `time.monotonic`, which steps by about 15.6 ms on Windows with Python 3.12: a 99th percentile near
  30 ms or a maximum near 100 ms from such a run settles nothing. Its memory, handle, CPU and
  correctness results are not affected.
- **Start the four-hour run as a module**, `python -m tools.stage3_soak OUT_DIR`, from the root of the checkout.
  Started by its path, Python keeps the tool's own parsed text for the whole run and 3 MB of it count as
  Spindle's. `started_as` in the result says which it was.
- **`stage3_soak.py` writes as it goes:** raw tick times every 5 seconds, samples every 30, everything else
  every minute and after each problem. `summary.json` says `INCOMPLETE` until the run has finished, so a
  crash, a kill or a power cut leaves what was collected, marked as such.
- A check that had nothing to look at makes a soak `INCOMPLETE` and is named under `not_exercised`. A failed
  check gives `FAILED` (`FAIL` in `spotify_soak.py`), also when the run was stopped afterwards.

## The installer

`packaging/spindle.iss`, compiled by the build script. For one Windows user, without administrator
rights:

- Installs into `%LOCALAPPDATA%\Programs\Spindle`, with one Start Menu shortcut that carries the
  same taskbar identity as the app. x64 Windows 10 version 1809 or later. Windows on Arm can run x64
  programs, so Setup allows it; Spindle has not been tried there.
- The profile, `%LOCALAPPDATA%\Spindle`, is a different folder. Setup and the uninstaller never read or
  change it, and refuse it as a place to install. Sign-ins in Credential Manager are kept too.
  Deleting them stays where it was: in Spindle's own settings, or by hand.
- **Spindle is open:** Setup and the uninstaller say so and wait for the streamer to quit it and
  click OK or Retry. They never close it. Spindle holds a named mutex for this
  (`spindle/running_mutex.py`); 0.9.0 and earlier do not have it (see below).
- **Repair or reinstall:** run Setup again. Every file is written again.
- **Older files:** each package carries `packaged-files.txt`, the SHA-256 and path of its files. Setup
  reads the installed list before it copies and afterwards removes files the new version does not
  have, only when they are still exactly the recorded ones. No wildcard is used, and nothing
  outside the folder or behind a link is touched. Setup and the uninstaller stop if a folder they
  would use is a junction or a symbolic link.
- **Setup is interrupted:** the app folder may hold files of both versions. Run the same Setup again.
  The new `packaged-files.txt` is the last file it installs, so until then the older list is still
  there and the next run removes the older version's files. The profile is not involved.
- **Uninstall:** removes the files Setup installed, the shortcut and the entry in Windows' app list.
  Files added to the folder by hand stay.

**From a portable 0.9.0.** Setup does not look for or remove the portable folder. Both use the same
profile, so nothing has to be moved. Quit 0.9.0 first: Setup cannot see that it is open, and
opening the new Spindle while 0.9.0 runs only brings 0.9.0 forward. Delete the old folder once the
new one works.

### Try it on a throwaway machine

With 64-bit Python 3.12 and a checkout. Without the libraries of the first line the check stops half
way and leaves Spindle installed.

```powershell
python -m pip install -r packaging\build-lock.txt
python tools\check_installer.py <folder>\Spindle-v1.0.0-Setup-x64.exe `
  --manifest <folder>\Spindle-v1.0.0-build-manifest.json --disposable-machine
```

This installs, compares, repairs, upgrades, stops an upgrade part way (by holding one file open) and
runs Setup again, tries an open Spindle and a linked folder, uninstalls, and checks that an
invented profile is untouched. It never starts Spindle. It refuses a machine
that has a Spindle profile or an installed Spindle. Use a disposable VM or a new Windows account,
never the owner's PC.

## Signing

Off unless asked for. An unsigned installer says so on its Ready page, and the manifest says
`not code-signed`. Windows may warn about both downloads.

To sign, give the build a script that signs the one file named by its last argument:

```powershell
python tools\build_candidate.py <new folder> --version 1.0.0 --require-installer --sign-with C:\signing\sign.ps1
```

The script (`.ps1`, `.exe` or `.py`) is the owner's and stays outside the repository, with whatever
certificate or account it needs. The build signs every program file that has no signature yet (seven
in the current package, one of them `Spindle.exe`; Qt, Python and Microsoft files keep their
own), then packs, and Inno Setup signs the installer and its uninstaller with the same script.
Windows then checks every signature. A script that fails, a signature Windows does not accept, or
one without a time stamp stops the build. This has only been tried with stand-in scripts.

## CI

`.github/workflows/ci.yml` has read-only permissions and no release step.

- **main:** builds the zip through the same script and keeps it as an artifact for 14 days.
- **feature/v1.0.0-stage3:** after the tests, builds the candidate. GitHub lists Inno Setup 6.7.1 on
  the `windows-latest` image (checked 23 December 2026), so the job also builds the installer
  and runs `check_installer.py` on the runner. If the image no longer has it, the job warns and
  skips that part; it installs nothing. Only the manifest and checksums are uploaded, for 5 days:
  artifacts of a public repository can be downloaded by anyone signed in to GitHub, and an
  unreviewed candidate should not be.

A CI build and a local build are different builds. Qualify and publish one of them, and check its
own `SHA256SUMS.txt`.

## Rollback

**Before upgrading from 0.9.0, copy the profile by hand.** 0.9.0 and 1.0.0 use the same request
database version (2), so Spindle makes no backup of its own for this upgrade. With Spindle closed:

```powershell
Copy-Item "$env:LOCALAPPDATA\Spindle" "$env:LOCALAPPDATA\Spindle-before-1.0.0" -Recurse
```

**Back to 0.9.0**, with every Spindle closed:

1. Uninstall 1.0.0 (Windows Settings, Apps), or delete the portable folder. The profile stays.
2. Rename `%LOCALAPPDATA%\Spindle`, and put the copy from before the upgrade in its place.
3. Run 0.9.0 from its zip (checksum in its release notes).

Going back without the copy is possible because the database version is the same, but not advised:
0.9.0 drops the settings it does not know the first time it saves, and does not know about
Channel Points, so points still waiting to be returned or completed stay that way until 1.0.0 runs
again. Do not run two versions in turns on one profile.

**An older request database** (0.7.0 or a 0.8 development build) is backed up before it is upgraded,
as `requests.db.pre-v<N>-<time>.bak` in the profile. To put one back, quit Spindle and run
`.\Spindle.exe --restore-backup "<backup file>"` in its folder: it asks first,
refuses while Spindle runs, and keeps the current database beside it.

**A bad package:** keep its folder, note its commit and checksums, and build the previous commit into
a new folder. Never patch a built package: its checksums and manifest would no longer describe it.

## Not verified yet

- The installer on a person's own Windows account, with the screens it shows, and an upgrade with a
  real 0.9.0 folder beside it.
- Starting an installed copy, and seeing the version and commit in its About and support bundle.
- Real signing.

Spindle's own licence is `LICENSE` in the repository. The build puts it in the package as
`LICENSE.txt`.
