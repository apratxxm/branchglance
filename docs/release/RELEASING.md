# Releasing

How a Branchglance release goes from a commit to a published GitHub release. The build and signing are automated by [`.github/workflows/release.yml`](../../.github/workflows/release.yml); a maintainer prepares the commit, approves signing and publishes.

## Versioning

[Semantic Versioning](https://semver.org), pre-1.0:

| Change | Bump | Example |
|---|---|---|
| New feature or visible behaviour change | minor | 0.1.0 → 0.2.0 |
| Bug fix only | patch | 0.2.0 → 0.2.1 |

From 0.7.0, releases are published as normal GitHub releases, so the latest-download link works. The workflow still drafts them as pre-releases. Builds carry the commit after a `+`, for example `0.2.0+910b6d3`.

## 1. Prepare the release commit

1. Set `__version__` in `token_tracker/_version.py` to the new version (the Windows build, macOS build and release workflow all read it), and update the version asserted in `tests/test_installer_build.py`.
2. In `CHANGELOG.md`, rename `[Unreleased]` to `[<version>] - <YYYY-MM-DD>` and add a fresh empty `[Unreleased]` above it. Update the compare links at the bottom.
3. Write `docs/release/RELEASE_NOTES_<version>.md`: a short highlights list, install steps, known limitations and a privacy summary. The release workflow uses this file as the release body; without it, GitHub generates notes using [`.github/release.yml`](../../.github/release.yml).
4. Run both test suites and walk through the [release checklist](RELEASE_CHECKLIST.md) on a disposable VM.
5. Remove the "(0.2.0)" availability notes from `README.md` that the release makes obsolete.
6. Merge to `master`.

## 2. Tag

```sh
git tag -a v<version> -m "Branchglance <version>"
git push origin v<version>
```

The tag must be `v` + the version in `packaging/build.py`, and the top version heading in `CHANGELOG.md` must match, or the workflow stops at its first step.

## 3. Build and sign

Pushing the tag starts the **Windows release** workflow (you can also run it manually against an existing tag). It:

1. Builds and tests the release with `packaging/build.py` and uploads the unsigned components.
2. Submits the components to SignPath. **Approve the request in SignPath** (a manual approval is required).
3. Packages the signed components into `BranchglanceSetup.exe` and submits that to SignPath. **Approve this second request too.**
4. Creates a **draft** GitHub release containing the signed Setup, the signed components archive and their `.sha256` files.

If the SignPath variables or token are not configured, signing is skipped. With the repository variable `ALLOW_UNSIGNED_PRERELEASE` set to `true`, the workflow then creates an **unsigned** draft pre-release; otherwise it keeps only an unsigned build artifact. One-time SignPath setup is in [SIGNPATH_SETUP.md](SIGNPATH_SETUP.md); the policy is in the [code signing policy](../CODE_SIGNING_POLICY.md).

## 4. Publish

1. Open the draft release. Check the assets, hashes and that Setup's Authenticode publisher and version are correct.
2. For a final version, untick **Set as a pre-release** and tick **Set as the latest release**. The README's download button needs a latest release. Leave a release candidate, such as `0.8.0-rc.1`, as a pre-release.
3. Publish. The workflow never publishes for you.

## macOS

There is no macOS installer download yet. macOS users build from source with `./macos/build.sh install`; see the [macOS guide](../../macos/README.md).

## If something goes wrong

- **Tag/version mismatch:** delete the tag locally and on `origin`, fix the commit, and tag again. Never reuse a tag that was published.
- **Signing request rejected or timed out:** inspect it in SignPath and re-run the workflow against the same tag.
- **Draft refused because the tag moved:** the tag must still point at the built commit. Re-tag and rebuild.
