#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
dest=findall/room/nocturne
mkdir -p "$dest/mobile"
src=render/nocturne
atlas() {
  local group=$1 first=$2 last=$3 name=$4
  local row frames=()
  for ((row=first;row<=last;row++));do
    frames+=("$src/home/$(printf '%s_%03d.png' "$group" "$row")")
  done
  # 5 columns of independent 768 x 640 optical poses, no generated in-betweens.
  magick montage "${frames[@]}" -tile 5x -geometry 768x640+0+0 -background none -quality 90 "$dest/$name.webp"
}
# Diffuse only the bright practical lights. Keep the whiskers, paper grain and
# dark wood sharp and use the same print curve for paused frames and motion.
grade="format=yuv444p,split[print][source];[source]lutyuv=y='max(0,(val-146)*2.44)':u=128:v=128,gblur=sigma=27[diffusion];[print][diffusion]blend=c0_mode=screen:c0_opacity=0.13,eq=contrast=1.027:saturation=0.856:brightness=-0.002,curves=r='0/.026 .16/.162 .64/.64 1/.992':g='0/.026 .3/.302 .66/.67 1/.978':b='0/.033 .16/.172 .68/.688 1/.951'"
film() {
  "${FFMPEG:-ffmpeg}" -v error -nostdin -y -framerate "${5:-30}" -start_number "$1" -i "$src/$bay/take%03d.png" -frames:v "$2" -filter_threads 5 -vf "$grade,format=yuv420p" -an -c:v libx264 -preset fast -threads 5 -crf "$3" -g 30 -movflags +faststart "$dest/$bay-$4.mp4"
  "${FFMPEG:-ffmpeg}" -nostdin -v error -y -i "$dest/$bay-$4.mp4" -vf scale=1152:648:flags=lanczos -an -c:v libx264 -threads 4 -preset fast -crf 20 -g 30 -movflags +faststart "$dest/mobile/$bay-$4.mp4"
}
if [[ $# == 0 ]]; then set -- home fern luna atlas iris;fi
for bay in "$@"; do
  if [[ "$bay" == follow ]];then
    atlas follow 0 24 left
    atlas follow 25 48 right
  elif [[ "$bay" == read ]];then
    atlas read 0 32 reading
  elif [[ "$bay" == home ]];then
    cwebp -quiet -q 95 ref/walnut-set.png -o "$dest/study.webp"
    if [[ -z "${ACTIONS:-}" ]];then bash "$0" follow read;fi
    for shot in ${ACTIONS:-breathe scratch scratchLeft listen pat wash doze}; do
      case "$shot" in
        breathe) n=108;d=33;loop=0;;
        scratch) n=80;d=33;loop=1;;
        scratchLeft) n=86;d=33;loop=1;;
        wash) n=117;d=33;loop=1;;
        pat) n=80;d=33;loop=1;;
        listen) n=98;d=33;loop=1;;
        doze) n=139;d=33;loop=1;;
      esac
      frames=("$src/home/${shot}_"???.png)
      [[ ${#frames[@]} -eq $n ]] || { echo "Incomplete $shot";exit 1; }
      img2webp -loop "$loop" -lossy -m 3 -q 87 -d "$d" "${frames[@]}" -o "$dest/$shot.webp"
    done
    cwebp -quiet -q 95 "$src/home/follow_024.png" -o "$dest/rest.webp"
  else
    files=("$src/$bay"/take???.png)
    [[ ${#files[@]} -eq 363 ]] || { echo "Incomplete $bay";exit 1; }
    film 378 36 17 glance 24
    if [[ -n "${END_ONLY:-}" ]];then continue;fi
    film 51 119 18 track
    film 170 130 17 carry
    film 300 48 18 look
    film 348 30 18 question
    for frame in 051 169 299 377;do
      "${FFMPEG:-ffmpeg}" -nostdin -v error -i "$src/$bay/take$frame.png" -filter_threads 5 -vf "$grade,format=yuv420p,format=rgb24" -frames:v 1 -f image2pipe -c:v png - |
        cwebp -quiet -q 92 -o "$dest/$bay-$frame.webp" -- -
    done
  fi
done
