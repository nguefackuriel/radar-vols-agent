# Safe .env reader (the file is never executed): KEY=value, quotes are optional and
# values may contain spaces. Variables already set in the environment win.
load_env() {
  local file="${1:-.env}" line k v
  [ -f "$file" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    [[ "$line" =~ ^[[:space:]]*(#|$) ]] && continue
    [[ "$line" =~ ^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]] || continue
    k="${BASH_REMATCH[2]}"; v="${BASH_REMATCH[3]}"
    v="${v#"${v%%[![:space:]]*}"}"; v="${v%"${v##*[![:space:]]}"}"
    if [[ "$v" =~ ^\"(.*)\"$ ]] || [[ "$v" =~ ^\'(.*)\'$ ]]; then v="${BASH_REMATCH[1]}"; fi
    [ -z "${!k+x}" ] && export "$k=$v"
  done < "$file"
  return 0
}

# Forget the variables that come from a .env file, so that a long-lived process (the scheduler)
# does not pass old values to its jobs: each job then reads .env again and sees the latest edit.
forget_env() {
  local file="${1:-.env}" line
  [ -f "$file" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    [[ "$line" =~ ^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)= ]] && unset "${BASH_REMATCH[2]}"
  done < "$file"
  return 0
}
