#!/bin/sh
# Install Crystal Studio, and optionally a pokecrystal checkout to open it on.
#
#   curl -sSL https://raw.githubusercontent.com/ricccec/crystal-studio/main/install.sh | sh
#   curl -sSL .../install.sh | sh -s -- --dry-run
#
# Everything goes under your home directory, and nothing runs with sudo.
# Run it again at any time: a step whose result is already there is skipped.

set -eu

REF="${CRYSTAL_STUDIO_REF:-main}"
GITHUB="https://github.com/ricccec"
PYPROJECT_URL="${CRYSTAL_STUDIO_PYPROJECT_URL:-https://raw.githubusercontent.com/ricccec/crystal-studio/$REF/pyproject.toml}"
POKECRYSTAL_URL="https://github.com/pret/pokecrystal"
CHECKOUT_DIR="${CRYSTAL_STUDIO_CHECKOUT:-$HOME/crystal-studio/pokecrystal}"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/crystal-studio"
BIN_DIR="$HOME/.local/bin"
CHECKOUT_BRANCH="main"

# Downloads are pinned by version and checked against the SHA-256 GitHub
# reports for each release asset. SameBoy's own SHA2-256SUMS file disagrees with
# its cocoa asset for v1.0.5 (measured 2026-11-29), so GitHub's digest is used.
RGBDS_DEFAULT_VERSION="1.0.1"
RGBDS_1_0_1_MACOS_SHA256="2f6f13c6ec984313656c07b08d97dfcd3a471c7d3901d3ff486e5814bb503645"
RGBDS_1_0_1_LINUX_X86_64_SHA256="80a5cad8dae27e24e46a93041352c47cadbc165103983f41c2b3082c42f6dad9"
SAMEBOY_VERSION="1.0.5"
SAMEBOY_COCOA_SHA256="a80890e3b9ef59c31cb4da458f30b13430ec2b887d9f884cea4cb55376e2a3ef"
SAMEBOY_APP="$HOME/Applications/SameBoy.app"

STEPS=7
DRY_RUN=0
ASSUME_YES=0
SKIP_CHECKOUT=0
SKIP_SAMEBOY=0
OPEN_AFTER=""
RGBDS_PATH_DIR=""
INSTALLED_UV=0

# -- output --------------------------------------------------------------- #

# Colours only when the output is a terminal, so a log stays plain text.
if [ -t 1 ]; then
    BOLD_CYAN='\033[1;36m' GREEN='\033[32m' BLUE='\033[34m' YELLOW='\033[33m' RED='\033[31m' RESET='\033[0m'
else
    BOLD_CYAN='' GREEN='' BLUE='' YELLOW='' RED='' RESET=''
fi
# Questions only ever go to the terminal, so they are always coloured.
PROMPT_COLOUR='\033[1;35m' PROMPT_RESET='\033[0m'

say() { printf '%s\n' "$*"; }
step() { printf "\n${BOLD_CYAN}[%s/%s] %s${RESET}\n" "$1" "$STEPS" "$2"; }
note() { printf '      %s\n' "$*"; }
found() { printf "      ${GREEN}%s${RESET}\n" "$*"; }
fetching() { printf "      ${BLUE}%s${RESET}\n" "$*"; }
warn() { printf "      ${YELLOW}warning:${RESET} %s\n" "$*"; }
die() { printf "${RED}error:${RESET} %s\n" "$*" >&2; exit 1; }

# Run a command, or in a dry run only show it.
run() {
    if [ "$DRY_RUN" -eq 1 ]; then
        printf '      would run: %s\n' "$*"
    else
        "$@"
    fi
}

usage() {
    cat <<EOF
Install Crystal Studio, and optionally a pokecrystal checkout to open it on.

Options:
  --dry-run       show what would be done, and change nothing
  --yes           accept every default without asking
  --no-checkout   skip cloning pokecrystal
  --no-sameboy    skip downloading SameBoy
  --open PATH     at the end, open Crystal Studio on PATH without asking
  -h, --help      show this help

Environment:
  CRYSTAL_STUDIO_REF        the branch or tag to install (default: main)
  CRYSTAL_STUDIO_CHECKOUT   where to clone pokecrystal (default: ~/crystal-studio/pokecrystal)
EOF
}

parse_args() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --dry-run) DRY_RUN=1 ;;
            --yes) ASSUME_YES=1 ;;
            --no-checkout) SKIP_CHECKOUT=1 ;;
            --no-sameboy) SKIP_SAMEBOY=1 ;;
            --open) [ $# -ge 2 ] || die "--open needs a path"; OPEN_AFTER="$2"; shift ;;
            -h|--help) usage; exit 0 ;;
            *) die "unknown option: $1 (see --help)" ;;
        esac
        shift
    done
}

# -- asking --------------------------------------------------------------- #

# Under `curl | sh` standard input is this script, so questions go to the
# terminal. With no terminal, or with --yes, the default answer is taken.
can_ask() { [ "$ASSUME_YES" -eq 0 ] && [ -r /dev/tty ] && [ -w /dev/tty ]; }

# The indent defaults to the one under a step heading; pass "" for none.
ask_yes_no() {  # question, default (y/n), [indent]
    if ! can_ask; then
        [ "$2" = "y" ]
        return
    fi
    hint="[Y/n]"; [ "$2" = "n" ] && hint="[y/N]"
    printf "%s${PROMPT_COLOUR}%s %s${PROMPT_RESET} " "${3-      }" "$1" "$hint" > /dev/tty
    read -r answer < /dev/tty || answer=""
    case "${answer:-$2}" in [Yy]*) return 0 ;; *) return 1 ;; esac
}

ask_path() {  # question, default
    if ! can_ask; then
        printf '%s' "$2"
        return
    fi
    printf "      ${PROMPT_COLOUR}%s [%s]${PROMPT_RESET} " "$1" "$(tilde "$2")" > /dev/tty
    read -r answer < /dev/tty || answer=""
    answer="${answer:-$2}"
    case "$answer" in
        "~") answer="$HOME" ;;
        "~/"*) answer="$HOME/${answer#"~/"}" ;;
    esac
    printf '%s' "$answer"
}

# -- helpers -------------------------------------------------------------- #

has() { command -v "$1" > /dev/null 2>&1; }

# A path under the home directory as people write it: ~/.local/bin.
tilde() {
    case "$1" in
        "$HOME"/*) printf '~/%s' "${1#"$HOME"/}" ;;
        *) printf '%s' "$1" ;;
    esac
}

sha256_of() {
    if has shasum; then shasum -a 256 "$1" | cut -d' ' -f1
    else sha256sum "$1" | cut -d' ' -f1
    fi
}

# Download a URL into a file, refusing it unless its SHA-256 matches.
fetch_verified() {  # url, file, sha256
    curl -fL --progress-bar -o "$2" "$1"
    got=$(sha256_of "$2")
    [ "$got" = "$3" ] || die "$1 has SHA-256 $got, expected $3; refusing to install it"
}

# 0 when version $1 is at least version $2 (dotted numbers).
version_at_least() {
    printf '%s\n%s\n' "$1" "$2" | awk -F. '
        NR == 1 { for (i = 1; i <= 3; i++) a[i] = $i + 0 }
        NR == 2 { for (i = 1; i <= 3; i++) b[i] = $i + 0 }
        END {
            for (i = 1; i <= 3; i++) {
                if (a[i] > b[i]) exit 0
                if (a[i] < b[i]) exit 1
            }
            exit 0
        }'
}

# The pokecrystal commit crystal-studio's tests pass against.
read_pinned_commit() {
    curl -fsSL "$PYPROJECT_URL" | awk '
        /^\[tool\.pret-test\.upstreams\.pokecrystal\]/ { inside = 1; next }
        /^\[/ { inside = 0 }
        inside && /^commit *=/ { gsub(/[" ]/, "", $0); sub(/^commit=/, ""); print; exit }'
}

# -- the steps ------------------------------------------------------------ #

print_banner() {
    cat <<'EOF'
   █████████                            █████            ████ 
  ███░░░░░███                          ░░███            ░░███ 
 ███     ░░░ ████████  █████ ████ ████████████   ██████  ░███ 
░███        ░░███░░███░░███ ░███ ███░░░░░███░   ░░░░░███ ░███ 
░███         ░███ ░░░  ░███ ░███░░█████ ░███     ███████ ░███ 
░░███     ███░███      ░███ ░███ ░░░░███░███ ██████░░███ ░███ 
 ░░█████████ █████     ░░███████ ██████ ░░█████░░█████████████
  ░░░░░░░░░ ░░░░░       ░░░░░███░░░░░░   ░░░░░  ░░░░░░░░░░░░░ 
                        ███ ░███                              
  █████████  █████     ░░██████     █████ ███                 
 ███░░░░░███░░███       ░░░░░░     ░░███ ░░░                  
░███    ░░░ ███████  █████ ████  ███████ ████   ██████        
░░█████████░░░███░  ░░███ ░███  ███░░███░░███  ███░░███       
 ░░░░░░░░███ ░███    ░███ ░███ ░███ ░███ ░███ ░███ ░███       
 ███    ░███ ░███ ███░███ ░███ ░███ ░███ ░███ ░███ ░███       
░░█████████  ░░█████ ░░████████░░█████████████░░██████        
 ░░░░░░░░░    ░░░░░   ░░░░░░░░  ░░░░░░░░░░░░░  ░░░░░░
EOF
}

explain_plan() {
    print_banner
    say ""
    [ "$DRY_RUN" -eq 1 ] && say "Dry run: nothing will be changed." && say ""
    say "Crystal Studio is a terminal IDE for Pokémon Gen-2 ROM hacking."
    say "This installer sets up the IDE and everything you need to get started."
    say ""
    say "Here's what it will do:"
    say ""
    say "  1. Check for required tools (git, curl and tar)"
    say "  2. Install uv, if needed, and configure your PATH"
    say "  3. Install Crystal Studio in an isolated Python environment"
    say "  4. Set up a pokecrystal checkout (optional)"
    say "  5. Install RGBDS, if needed, the toolchain used to build ROMs"
    say "  6. Install SameBoy, an emulator for running your ROM (optional)"
    say "  7. Offer to launch Crystal Studio"
    say ""
    say "Everything is installed under your home directory:"
    say "  - No sudo or administrator privileges required"
    say "  - No changes to your system Python environment"
    say "  - Optional components are only installed with your approval"
    say ""
    [ "$DRY_RUN" -eq 1 ] || { say "You can run with --dry-run to preview the commands."; say ""; }
    ask_yes_no "Ready to get started?" y "" || { say "Installation cancelled. Nothing was changed."; exit 0; }
}

check_platform() {
    step 1 "Checking your system"
    OS=$(uname -s)
    ARCH=$(uname -m)
    case "$OS" in
        Darwin|Linux) note "$OS $ARCH" ;;
        *) die "$OS is not supported. On Windows, run this inside WSL." ;;
    esac
    for tool in git curl tar; do
        has "$tool" || die "$tool is required and was not found"
    done
    [ "$OS" = "Darwin" ] && ! has unzip && die "unzip is required and was not found"
    note "git, curl and tar found"
}

ensure_uv() {
    step 2 "Checking for uv"
    if has uv; then
        UV=$(command -v uv)
        found "found $UV"
        return
    fi
    note "uv installs Python packages, and Python itself if you need it."
    fetching "Installing it from https://astral.sh/uv"
    if [ "$DRY_RUN" -eq 1 ]; then
        note "would run: curl -LsSf https://astral.sh/uv/install.sh | sh"
        UV="$BIN_DIR/uv"
        INSTALLED_UV=1
        return
    fi
    curl -LsSf https://astral.sh/uv/install.sh | sh
    INSTALLED_UV=1
    UV="$BIN_DIR/uv"
    [ -x "$UV" ] || UV=$(command -v uv) || die "uv was installed but cannot be found"
}

install_studio() {
    step 3 "Installing Crystal Studio ($REF)"
    run "$UV" tool install --reinstall \
        "git+$GITHUB/crystal-studio@$REF" \
        --with "git+$GITHUB/crystal-studio-api@$REF" \
        --with "git+$GITHUB/pret-toolkit@$REF"
    STUDIO="$("$UV" tool dir --bin 2>/dev/null || printf '%s' "$BIN_DIR")/crystal-studio"
}

clone_pokecrystal() {
    step 4 "Getting pokecrystal (optional)"
    say ""
    note "Crystal Studio needs a Pokémon Gen-2 disassembly to work with."
    note "We'll clone pokecrystal (the original Pokémon Crystal disassembly)"
    note "so you can explore the IDE right away."
    say ""
    note "Already have a compatible disassembly? You can skip this step."
    if [ "$SKIP_CHECKOUT" -eq 1 ] || ! ask_yes_no "Clone pokecrystal into $CHECKOUT_DIR?" y; then
        note "skipped"
        CHECKOUT_DIR=""
        return
    fi
    if [ -d "$CHECKOUT_DIR/.git" ]; then
        found "$CHECKOUT_DIR is already a git checkout; leaving it as it is"
        return
    fi
    [ -e "$CHECKOUT_DIR" ] && die "$CHECKOUT_DIR exists and is not a git checkout"
    pin=$(read_pinned_commit) || die "could not read the pinned commit from $PYPROJECT_URL"
    [ -n "$pin" ] || die "$PYPROJECT_URL names no pokecrystal commit"
    note "pinned commit: $pin, the one Crystal Studio is tested against"
    run mkdir -p "$(dirname "$CHECKOUT_DIR")"
    run git clone --progress --filter=blob:none --no-checkout "$POKECRYSTAL_URL" "$CHECKOUT_DIR"
    run git -C "$CHECKOUT_DIR" switch --quiet -c "$CHECKOUT_BRANCH" "$pin"
    short=$(printf '%s' "$pin" | cut -c1-7)
    note "We checked out pokecrystal at $short, on branch $CHECKOUT_BRANCH: the most recent"
    note "commit Crystal Studio is tested against, and known to work with it."
    note "Newer commits usually work too, but aren't tested. To update: git pull origin master"
}

ensure_rgbds() {
    step 5 "Checking for RGBDS, which builds the ROM"
    want="$RGBDS_DEFAULT_VERSION"
    if [ -n "$CHECKOUT_DIR" ] && [ -f "$CHECKOUT_DIR/.rgbds-version" ]; then
        want=$(tr -d ' \n' < "$CHECKOUT_DIR/.rgbds-version")
    fi
    if has rgbasm; then
        have=$(rgbasm --version 2>/dev/null | sed -n 's/^rgbasm v\{0,1\}\([0-9][0-9.]*\).*/\1/p')
        if [ "$have" = "$want" ]; then
            found "found rgbasm $have, the version pokecrystal asks for"
            return
        fi
        if [ -n "$have" ] && version_at_least "$have" "$want"; then
            found "found rgbasm $have; pokecrystal asks for $want, and newer versions usually work"
            return
        fi
        warn "found rgbasm ${have:-of unknown version} at $(command -v rgbasm); pokecrystal asks for $want"
    fi
    install_rgbds "$want"
}

install_rgbds() {  # version
    [ "$1" = "1.0.1" ] || { warn "no checked download for RGBDS $1; install it from https://rgbds.gbdev.io/install"; return; }
    case "$OS-$ARCH" in
        Darwin-*) asset="rgbds-macos.zip"; sum="$RGBDS_1_0_1_MACOS_SHA256" ;;
        Linux-x86_64) asset="rgbds-linux-x86_64.tar.xz"; sum="$RGBDS_1_0_1_LINUX_X86_64_SHA256" ;;
        *) warn "RGBDS publishes no build for $OS $ARCH; build it from https://rgbds.gbdev.io/install"; return ;;
    esac
    dest="$DATA_DIR/rgbds-$1"
    RGBDS_PATH_DIR="$dest"
    if [ -x "$dest/rgbasm" ]; then
        found "RGBDS $1 is already in $dest"
    else
        fetching "downloading RGBDS $1 into $dest"
        if [ "$DRY_RUN" -eq 1 ]; then
            note "would download https://github.com/gbdev/rgbds/releases/download/v$1/$asset"
        else
            tmp=$(mktemp -d)
            fetch_verified "https://github.com/gbdev/rgbds/releases/download/v$1/$asset" "$tmp/$asset" "$sum"
            mkdir -p "$dest"
            case "$asset" in
                *.zip) unzip -q -o "$tmp/$asset" -d "$dest" ;;
                *) tar -xJf "$tmp/$asset" -C "$dest" ;;
            esac
            rm -rf "$tmp"
        fi
    fi
    if has rgbasm; then
        warn "an older rgbasm comes first on your PATH. Crystal Studio uses the one on PATH,"
        warn "so put $dest before $(dirname "$(command -v rgbasm)") in PATH, or upgrade that one."
        return
    fi
    run mkdir -p "$BIN_DIR"
    for tool in rgbasm rgblink rgbfix rgbgfx; do
        run ln -sf "$dest/$tool" "$BIN_DIR/$tool"
    done
    note "linked into $BIN_DIR"
}

sameboy_found() {
    [ -n "${SAMEBOY_BIN:-}" ] && [ -e "$SAMEBOY_BIN" ] && return 0
    has sameboy || has SameBoy && return 0
    [ "$OS" = "Darwin" ] && [ -n "$(mdfind "kMDItemCFBundleIdentifier == 'com.github.liji32.sameboy'" 2>/dev/null | head -1)" ] && return 0
    [ -d "$SAMEBOY_APP" ]
}

ensure_sameboy() {
    step 6 "Checking for SameBoy, which boots the ROM (optional)"
    if sameboy_found; then
        found "found SameBoy"
        return
    fi
    note "SameBoy is only needed to boot the game from the IDE; everything else works without it."
    if [ "$OS" != "Darwin" ]; then
        warn "SameBoy publishes no Linux build. Install it from your distribution, or build it"
        warn "from https://github.com/LIJI32/SameBoy, and put 'sameboy' on PATH."
        return
    fi
    if [ "$SKIP_SAMEBOY" -eq 1 ] || ! ask_yes_no "Download SameBoy $SAMEBOY_VERSION into $SAMEBOY_APP?" y; then
        note "skipped"
        return
    fi
    fetching "downloading SameBoy $SAMEBOY_VERSION into $SAMEBOY_APP"
    asset="sameboy_cocoa_v$SAMEBOY_VERSION.zip"
    if [ "$DRY_RUN" -eq 1 ]; then
        note "would download https://github.com/LIJI32/SameBoy/releases/download/v$SAMEBOY_VERSION/$asset"
    else
        tmp=$(mktemp -d)
        fetch_verified "https://github.com/LIJI32/SameBoy/releases/download/v$SAMEBOY_VERSION/$asset" "$tmp/$asset" "$SAMEBOY_COCOA_SHA256"
        mkdir -p "$(dirname "$SAMEBOY_APP")"
        unzip -q -o "$tmp/$asset" -d "$(dirname "$SAMEBOY_APP")"
        rm -rf "$tmp"
    fi
    # A wrapper rather than a symlink: the app finds its bundle from its own
    # path, and `exec` keeps the PID the IDE tracks.
    run mkdir -p "$BIN_DIR"
    if [ "$DRY_RUN" -eq 1 ]; then
        note "would write $BIN_DIR/sameboy, which runs $SAMEBOY_APP"
    else
        printf '#!/bin/sh\nexec "%s/Contents/MacOS/SameBoy" "$@"\n' "$SAMEBOY_APP" > "$BIN_DIR/sameboy"
        chmod +x "$BIN_DIR/sameboy"
    fi
}

# The startup file of the user's login shell, as they would write it.
shell_startup_file() {
    case "$(basename "${SHELL:-sh}")" in
        zsh) printf '~/.zshrc' ;;
        bash) printf '~/.bashrc' ;;
        *) printf '~/.profile' ;;
    esac
}

explain_bin_dir_missing_from_path() {
    warn "the crystal-studio command is in $(tilde "$BIN_DIR"), which this terminal's PATH doesn't include yet."
    if [ "$INSTALLED_UV" -eq 1 ]; then
        note "To use it in this terminal, run:"
        note "    source $(tilde "$BIN_DIR")/env"
        return
    fi
    rc=$(shell_startup_file)
    note "Add this line to $rc:"
    note "    export PATH=\"\$HOME/.local/bin:\$PATH\""
    note "then run:"
    note "    source $rc"
}

offer_to_open() {
    step 7 "Done"
    case ":$PATH:" in
        *":$BIN_DIR:"*) ;;
        *) explain_bin_dir_missing_from_path ;;
    esac
    target="$OPEN_AFTER"
    if [ -z "$target" ]; then
        can_ask || { note "run 'crystal-studio' inside a disassembly to open it"; return; }
        ask_yes_no "Open Crystal Studio now?" y || { note "run 'crystal-studio' inside a disassembly to open it"; return; }
        target=$(ask_path "Which repo?" "${CHECKOUT_DIR:-$PWD}")
    fi
    if [ "$DRY_RUN" -eq 1 ]; then
        note "would run: crystal-studio --root $target"
        return
    fi
    [ -d "$target" ] || die "$target is not a directory"
    if [ -n "$RGBDS_PATH_DIR" ]; then PATH="$RGBDS_PATH_DIR:$PATH"; fi
    PATH="$BIN_DIR:$PATH"
    export PATH
    exec "$STUDIO" --root "$target" < /dev/tty
}

main() {
    parse_args "$@"
    explain_plan
    check_platform
    ensure_uv
    install_studio
    clone_pokecrystal
    ensure_rgbds
    ensure_sameboy
    offer_to_open
}

main "$@"
