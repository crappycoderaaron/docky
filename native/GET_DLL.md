# Getting LibreHardwareMonitorLib.dll

One-time step, done once by a developer — end users never see this.
Free (MPL-2.0 license, redistribution allowed).

## Option A — via .NET CLI (simplest)
```
dotnet add package LibreHardwareMonitorLib
```
Then copy `LibreHardwareMonitorLib.dll` from the NuGet package's
`lib/net472/` (or similar) folder into this `native/` directory.

## Option B — download the .nupkg directly
1. https://www.nuget.org/packages/LibreHardwareMonitorLib
2. "Download package" → it's a .zip, extract it.
3. Copy `lib/net472/LibreHardwareMonitorLib.dll` here.

## Commit it
This file is small (a few hundred KB) and the CI workflow expects it at
`native/LibreHardwareMonitorLib.dll` — commit it to the repo so the
GitHub Actions Windows build can pick it up without any manual step on
every build.
