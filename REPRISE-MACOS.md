# Reprise : installer et valider StemTube Desktop (variante macOS) sur ce Mac

## Contexte

Tu es sur un **Hackintosh Intel sous macOS Sequoia** (i5-7400, 4 cœurs, **8 Go de RAM**, pas de GPU utilisable — iGPU Intel HD 630). L'utilisateur ne code pas lui-même : fais tout toi-même, explique simplement, et demande-lui seulement ce que toi tu ne peux pas faire (mots de passe admin, cliquer dans des fenêtres).

Le dépôt GitHub `benasterisk/stemtube-desktop-app` a une branche **`macos-variant`** (commit `d0ca86d`) qui ajoute le support macOS non packagé, préparée dans une session cloud. Elle est strictement identique au mode Windows/Linux : `setup_desktop.py` puis `launcher.py`. Tout est documenté dans le dépôt : lis **`docs/MACOS.md`** et la section « macOS variant » de **`CLAUDE.md`** avant d'agir.

## Mission

Installer la variante sur ce Mac, la lancer, et la valider de bout en bout. Corriger sur place tout ce qui casse.

### 1. Prérequis (vérifie, installe ce qui manque)

- **Python 3.12 de python.org** (installeur « macOS 64-bit universal2 », inclut Tkinter). `python3.12 --version` doit répondre. Le Python d'Homebrew n'a pas Tkinter par défaut.
- **Xcode Command Line Tools** : `xcode-select -p` doit répondre, sinon `xcode-select --install` (fenêtre à valider par l'utilisateur).
- **Homebrew + ffmpeg** : `ffmpeg -version` (sur Intel, brew installe dans `/usr/local/bin`).

### 2. Installation

```bash
git clone -b macos-variant https://github.com/benasterisk/stemtube-desktop-app.git
cd stemtube-desktop-app
python3.12 setup_desktop.py
```

Le setup est long (PyTorch, modèles ML, compilation de madmom). Surveille les étapes sensibles sur ce matériel :
- **torch/torchaudio doivent s'installer en 2.2.2** (dernières wheels Intel-mac — ne jamais upgrader torch dans ce venv).
- **madmom** se compile depuis git avec clang (`--no-build-isolation`) ; en cas d'échec, c'est en général les Xcode CLT.
- **faster-whisper** est « best effort » sur Intel mac : si son install échoue, c'est accepté (seules les paroles sont désactivées), continue.

### 3. Lancement et validation

```bash
source venv/bin/activate
python launcher.py
```

Attendu : serveur Flask sur `http://127.0.0.1:5011`, ouverture du navigateur par défaut, petite fenêtre de contrôle Tk. Teste ensuite dans l'ordre :
1. Upload d'un fichier audio local (MP3/WAV) ;
2. Extraction de stems avec le modèle **`htdemucs`** (4 stems — PAS `htdemucs_6s`, trop lourd pour 8 Go ; compte ~3 à 5× la durée du morceau sur ce CPU) ;
3. Après extraction : grille de beats, accords, clé détectée ;
4. Mixeur (lecture des stems), pistes MIDI, export PDF de la grille d'accords.

Le niveau de séparation MSST doit rester indisponible (CUDA uniquement) : c'est normal.

### 4. En cas de problème

Corrige directement dans le clone local, commite sur la branche **`macos-variant`** et pousse. Messages de commit en anglais, dans le style du dépôt. Note chaque correctif macOS découvert dans `docs/MACOS.md` (et `CLAUDE.md` si c'est un piège durable, comme les « gotchas » Linux existants).

### 5. Fin de validation

Résume à l'utilisateur : ce qui marche, les temps d'extraction constatés, ce qui a été corrigé/poussé. La suite (packaging `.app`/DMG, puis tests Apple Silicon M1+ par des amis — MPS opt-in via `STEMTUBE_USE_MPS=1`) se fera après cette validation.
