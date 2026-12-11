# XPORT — мост Blender ↔ Houdini

Аддон Blender и нода-экспортёр для Houdini: двусторонний пайплайн ассетов —
экспорт ригов, мешей и материалов B→H и импорт USD-стейджа и анимированных
glTF-персонажей H2B.

*English documentation: [README.md](README.md)*

## Требования

- Blender 5.2+ (проверено на 5.3)
- Houdini 20.5+ (проверено на 21.0)

## Установка

1. `h2b_exporter.hdalc` из релизного архива → `~/Documents/houdiniXX.X/otls/`.
2. Аддон: Blender → Preferences → Add-ons → Install from Disk (zip релиза).
3. Панель: 3D Viewport → Sidebar (`N`) → вкладка **XPORT**.

## Что умеет

- **B→H**: экспорт выделенных объектов — FBX-риги, меши, USD; сборка
  компонентной сцены (`cgeo → cgv → cm → cout`) выполняется нодой
  `h2b::exporter::2.0` по job-протоколу.
- **H→B USD**: кнопка `Import USD (displayed stage)` пишет displayed LOP
  flattenstage-слоем в `geo/h2b/` и импортирует результат в Blender;
  `geo.usdc` пересобирается только при изменении входов.
- **H→B glTF**: `Import Animated (glTF)` — арматура, скин и action, замена
  объектов по имени.
- **Playback**: бейк ветки в `baked_playback.usd` и sublayer с display-флагом.
- **Job-протокол**: `export_usd`, `export_gltf`, `build`, `build_rig_chain`,
  `playback`, `ping`; задания пишутся аддоном в `<base>/xport/jobs/`.

## Структура репозитория

| Путь | Содержимое |
|---|---|
| `work/houdini_bridge/` | исходники аддона (канон) |
| `work/docs/` | пользовательский мануал |
| `work/tests/` | headless-смоук-тесты |

## Известные ограничения

- Текстуры H→B берутся из файловой системы Houdini-машины (абсолютные пути в
  `matprops.json`); Curves/particles/VDB — без материалов.
- B→H: текстуры живут в `<blend>/geo/b2h/textures/` — при переносе .blend на
  другую машину нужен переэкспорт.
- HDA существует в двух независимых копиях модуля (Sop/Lop defs).

## Отладка

- B→H: `~/b2h_log.txt`, `~/b2h_layers.usda`.
- H→B: `%USERPROFILE%/b2h_export_log.txt` и
  `%USERPROFILE%/b2h_blender_error.txt`.
- Перезагрузка аддона в Blender: F3 → Reload Scripts (или выключить/включить).

## Лицензия

GNU GPL v3.0 или новее — см. `LICENSE` и `NOTICE.md`.
