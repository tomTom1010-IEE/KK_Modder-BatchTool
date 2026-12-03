# SX runtime regression checks

These are opt-in test plugins, not files for players' BepInEx installations. Use a disposable CharaStudio session, no existing actors or unsaved scene. The launcher refuses to take over a running Studio. Both test plugins gate on a command-line flag, the StudioMCP write opt-in, the named session and the explicitly added actor.

To compile the production plugin from a standalone checkout, use [build.ps1](../../../runtime/ExtendedSkinning/build.ps1). Example from the repository root:

```powershell
./runtime/ExtendedSkinning/build.ps1 -Target KKS -Managed "$Game/CharaStudio_Data/Managed" -BepInExCore "$Game/BepInEx/core" -OutputDirectory ./build
```

Set `$Game` to your installation directory. For KK use `-Target KK` and the original KK installation. The following live tests also require the separate StudioMCP handoff fixtures; game assets, camera captures and third-party DLLs are not distributed in this repository.

1. Build both production DLLs with the handoff root's `build_runtime.ps1`. Build the probe for the same game with `build_probe.ps1 -Target KKS -Game <game> -Runtime <production-dll> -OutputDirectory <test-dir>` (or `KK`).
2. **KKS binding and registry:** use `make_list_controls.py <CompatSX-local.zipmod> <empty-output-dir>` to derive two temporary zipmods. Install those two **instead of** the original CompatSX zip, the unmodified His503 test zip, the KKS probe and the production DLL. Start a fresh Studio with the handoff's five-bone `scripts/start_studio.ps1 -Game <game> -Run <new-dir>`, then `scripts/drive_studio_mcp.py` with the packaged capture host/client. Check `pulse.result` and the named assertions in `frames.tsv`.
3. **KKS actual ME and screen checks:** use the original CompatSX zip with the handoff's CompatObserver, not the binding probe. Set `SBCST_COMPAT_SX=1` and `SBCST_COMPAT_ME_FIRST=1` for the **game process** before launch. Run the observer's `scripts/analyze.py <run>`, then this folder's `check_me_result.py <run>/analysis.json`. A completed capture alone does not prove that the fifth bone still deforms the picture. The optional `--pairs <two-wearer-run>/pairs.tsv` checks mesh identities and ownership, using the handoff's MeshPair observer and its two-actor driver in a separate run.
4. **KK actual ME and bones:** use the stock five-bone zip, the original KK Material Editor and the KK build of this probe. Pass `-KkMaterialCheck` to the same launcher, then use the one-actor drive script. This uses a separate startup flag so the historical KK camera probe stays idle. The sampler adds a morph to a *private* test mesh, moves/rotates the tail, invokes ME, and measures both reconstructed and subsequently deformed vertices. Use the historical camera probe and the default startup flag in another fresh session for the four-weight / hybrid silhouette comparison.
5. Remove only the temporary files installed for the test; the probes are not runtime dependencies. The handoff indexes raw evidence under `workstation-check/runtime-bindings-20261202/RESULTS.md`.

Verified in CharaStudio for 0.2.0: KKS retained a 122 px displacement before and after ME recalculated normals, with the shape key at 100. The other wearer and undeclared sibling were unchanged. The packaged His503 garment recovered 6,794 render vertices with more than four influences. KK retained its 73% morph and a 10 mm response to a 100 mm fifth-bone translation after ME; the independent KK camera test measured 0 px for S versus 43 px for hybrid. Both games recovered from missing/replaced bone instances without re-equipping. Maker, main game and VR were not covered.
