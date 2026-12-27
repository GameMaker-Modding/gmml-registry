# GMML Official Mod Registry

Static mod marketplace index for [**GMML — GameMaker Mod Loader**](https://github.com/GameMaker-Modding/gmml).

- Live index URL (GitHub Pages): `https://gamemaker-modding.github.io/gmml-registry/index.json`

## How It Works

1. Each registered mod has a minimal descriptor file under `mods/<mod_id>.json`.
2. GitHub Actions automatically polls each repository's latest GitHub Release, downloads its `.gmmod` archive, verifies `manifest.json`, computes its SHA256 hash, and publishes a static `index.json` to GitHub Pages.
3. GMML Launcher (**Marketplace** tab) and `gmml.exe` (`gmml search` / `gmml install <id>` / `gmml update`) fetch `index.json`, verify SHA256 checksums on download, and install mods atomically.

## Submitting Your Mod

1. Publish a GitHub Release in your mod repository with a valid `<id>-<version>.gmmod` archive attached (built with `gmml pack`).
2. Fork this repository and add `mods/<your_mod_id>.json`:

```json
{
  "id": "your_mod_id",
  "repo": "YourUser/your-mod-repo",
  "tags": ["hud", "utility"]
}
```

3. Open a Pull Request. Once merged, your mod will appear in the GMML Marketplace automatically, and future releases in your repository will be picked up without any further PRs.

## Local Validation

```bash
python3 scripts/build_index.py --check --offline
python3 scripts/build_index.py --out-dir site
```
