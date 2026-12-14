import json
from collections.abc import Callable
from pathlib import Path
from typing import Any


def parse_saved_fontsize(raw_val: object, choices: list[str]) -> str | None:
    val = str(raw_val).strip()
    if val in choices or (val.isdigit() and 12 <= int(val) <= 240):
        return val
    return None


def _parse_tipo(raw_val: Any, default_tipo: str) -> str:
    saved_tipo = str(raw_val).strip().upper()
    if saved_tipo in ("HIGHLIGHTS", "GAMEDAY", "FRIENDLY MATCH"):
        return saved_tipo
    return default_tipo


def build_setting_specs(
    *,
    default_top_text: str,
    default_sub_text: str,
    default_summary_text: str,
    default_format: str,
    default_yolo_model: str,
    default_line_color_label: str,
    default_title_effect_label: str,
    default_subtitle_effect_label: str,
    default_summary_effect_label: str,
    sanitize_yolo_model: Callable[[object], str],
    transition_choices: list[str],
    line_color_choices: dict[str, str],
    text_effect_labels: dict[str, str],
    font_size_choices: list[str],
    icon_style_choices: list[str],
) -> list[dict[str, Any]]:
    """Definizione dichiarativa dei campi salvati in EXTRA/gui_settings.json."""

    def _choice_parser(allowed: Any) -> Callable[[Any], str | None]:
        def _parse(val: Any) -> str | None:
            s = str(val)
            return s if s in allowed else None
        return _parse

    def _fs_parser(val: Any) -> str | None:
        return parse_saved_fontsize(val, font_size_choices)

    return [
        {"key": "base_dir", "attr": "base_dir_var", "kind": "str_nonempty"},
        {"key": "tipo", "attr": "tipo_var", "kind": "str", "parser": lambda v: _parse_tipo(v, default_top_text)},
        {"key": "sottotitolo", "attr": "sottotitolo_var", "kind": "str"},
        {"key": "sommario", "attr": "sommario_var", "kind": "str"},
        {"key": "formato", "attr": "formato_var", "kind": "str"},
        {"key": "ts_speed", "attr": "ts_speed_var", "kind": "str"},
        {"key": "before", "attr": "before_var", "kind": "str"},
        {"key": "after", "attr": "after_var", "kind": "str"},
        {"key": "model", "attr": "model_var", "kind": "str", "parser": sanitize_yolo_model, "serialize": sanitize_yolo_model},
        {"key": "device", "attr": "device_var", "kind": "str"},
        {"key": "conf", "attr": "conf_var", "kind": "str"},
        {"key": "alpha", "attr": "alpha_var", "kind": "str"},
        {"key": "gap", "attr": "gap_var", "kind": "str"},
        {"key": "imgsz", "attr": "imgsz_var", "kind": "str"},
        {"key": "verbose_logs", "attr": "verbose_logs_var", "kind": "bool"},
        {"key": "transition", "attr": "transition_var", "kind": "str", "parser": _choice_parser(transition_choices)},
        {"key": "flash", "attr": "flash_var", "kind": "bool"},
        {"key": "no_fade", "attr": "no_fade_var", "kind": "bool"},
        {"key": "duration", "attr": "duration_var", "kind": "str"},
        {"key": "line_color", "attr": "line_color_var", "kind": "str", "parser": _choice_parser(line_color_choices)},
        {"key": "title_effect", "attr": "title_effect_var", "kind": "str", "parser": _choice_parser(text_effect_labels)},
        {"key": "subtitle_effect", "attr": "subtitle_effect_var", "kind": "str", "parser": _choice_parser(text_effect_labels)},
        {"key": "summary_effect", "attr": "summary_effect_var", "kind": "str", "parser": _choice_parser(text_effect_labels)},
        {"key": "fhd_title_fontsize", "attr": "fhd_title_fontsize_var", "kind": "str", "legacy_key": "title_fontsize", "parser": _fs_parser},
        {"key": "fhd_subtitle_fontsize", "attr": "fhd_subtitle_fontsize_var", "kind": "str", "legacy_key": "subtitle_fontsize", "parser": _fs_parser},
        {"key": "fhd_summary_fontsize", "attr": "fhd_summary_fontsize_var", "kind": "str", "legacy_key": "summary_fontsize", "parser": _fs_parser},
        {"key": "reel_title_fontsize", "attr": "reel_title_fontsize_var", "kind": "str", "legacy_key": "title_fontsize", "parser": _fs_parser},
        {"key": "reel_subtitle_fontsize", "attr": "reel_subtitle_fontsize_var", "kind": "str", "legacy_key": "subtitle_fontsize", "parser": _fs_parser},
        {"key": "reel_summary_fontsize", "attr": "reel_summary_fontsize_var", "kind": "str", "legacy_key": "summary_fontsize", "parser": _fs_parser},
        {"key": "icon_style", "attr": "icon_style_var", "kind": "str", "parser": _choice_parser(icon_style_choices)},
    ]


class SettingsManager:
    """Gestisce lettura, sanitizzazione e scrittura di EXTRA/gui_settings.json."""

    def __init__(self, specs: list[dict[str, Any]], fallback_root: Path):
        self.specs = specs
        self.fallback_root = fallback_root.resolve()

    def file_path(self, base_dir_str: str | None = None) -> Path:
        root_str = (base_dir_str or "").strip()
        root = Path(root_str).resolve() if root_str else self.fallback_root
        return root / "EXTRA" / "gui_settings.json"

    def collect(
        self,
        owner: Any,
        last_normal_geometry: str,
        win_state: str,
    ) -> dict[str, Any]:
        base_dir_var = getattr(owner, "base_dir_var", None)
        data: dict[str, Any] = {
            "base_dir": base_dir_var.get().strip() if base_dir_var is not None else "",
            "window_geometry": last_normal_geometry,
            "window_state": win_state,
        }

        for spec in self.specs:
            key = spec["key"]
            if key == "base_dir":
                continue
            var = getattr(owner, spec["attr"], None)
            if var is None:
                continue
            val = bool(var.get()) if spec["kind"] == "bool" else var.get()
            serializer = spec.get("serialize")
            if callable(serializer):
                val = serializer(val)
            data[key] = val

        return data

    def save(
        self,
        owner: Any,
        last_normal_geometry: str,
        win_state: str,
        on_warning: Callable[[str], None] | None = None,
    ) -> None:
        try:
            base_dir_var = getattr(owner, "base_dir_var", None)
            cfg_path = self.file_path(base_dir_var.get() if base_dir_var is not None else None)
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            payload = self.collect(owner, last_normal_geometry, win_state)
            cfg_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception as exc:
            if on_warning:
                on_warning(f"[GUI][WARN] Impossibile salvare impostazioni: {exc}\n")

    def load(
        self,
        owner: Any,
        apply_geometry: Callable[[str, str], None] | None = None,
        on_warning: Callable[[str], None] | None = None,
    ) -> None:
        base_dir_var = getattr(owner, "base_dir_var", None)
        cfg_path = self.file_path(base_dir_var.get() if base_dir_var is not None else None)
        if not cfg_path.is_file():
            return

        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return

            if "base_dir" in data and data["base_dir"] and base_dir_var is not None:
                base_dir_var.set(str(data["base_dir"]))

            if apply_geometry and "window_geometry" in data and data["window_geometry"]:
                apply_geometry(str(data["window_geometry"]), str(data.get("window_state", "normal")))

            for spec in self.specs:
                key = spec["key"]
                if key == "base_dir":
                    continue
                var = getattr(owner, spec["attr"], None)
                if var is None:
                    continue

                raw_val = data.get(key, None)
                parser = spec.get("parser")

                if raw_val is None and "legacy_key" in spec and callable(parser):
                    legacy_val = data.get(spec["legacy_key"], None)
                    if legacy_val is not None:
                        parsed_legacy = parser(legacy_val)
                        if parsed_legacy is not None:
                            var.set(parsed_legacy)
                    continue

                if raw_val is None:
                    continue

                if spec["kind"] == "bool":
                    var.set(bool(raw_val))
                elif spec["kind"] == "str_nonempty":
                    if raw_val:
                        var.set(str(raw_val))
                else:
                    if callable(parser):
                        parsed = parser(raw_val)
                        if parsed is not None:
                            var.set(parsed)
                    else:
                        var.set(str(raw_val))
        except Exception as exc:
            if on_warning:
                on_warning(f"[GUI][WARN] Impossibile caricare impostazioni: {exc}\n")