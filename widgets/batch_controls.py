"""Selection-safe inspector bindings and mixed-value controls.

The numeric control's temporary sentinel is UI-only: it is never written to
project data. An explicitly chosen value applies to every compatible target.
"""
from contextlib import contextmanager
from PySide6.QtCore import Qt


@contextmanager
def blocked(*widgets):
    old = [w.blockSignals(True) for w in widgets]
    try:
        yield
    finally:
        for w, state in zip(widgets, old):
            w.blockSignals(state)


def mixed(values):
    return len(values) > 1 and any(v != values[0] for v in values[1:])


def selection_targets(primary, saved, provider=None):
    if primary is None:
        return []
    candidates = provider() if provider is not None else (saved or [primary])
    # Never let a stale or hidden inspector edit its old selection.
    if not any(item is primary for item in candidates):
        return []
    result = [primary]
    seen = {primary.get('id', id(primary))}
    for item in candidates:
        uid = item.get('id', id(item))
        if uid not in seen:
            seen.add(uid)
            result.append(item)
    return result


def before_edit(owner, key, targets):
    callback = getattr(owner, 'before_change', None)
    if callback is not None:
        callback(key, targets)


class MixedNumber:
    """A spinbox with an optional synchronised slider."""
    def __init__(self, spin, callback, slider=None):
        self.spin, self.slider, self.callback = spin, slider, callback
        self.minimum, self.maximum = spin.minimum(), spin.maximum()
        self.sentinel = self.minimum - spin.singleStep()
        self.is_mixed = False
        self.spin.valueChanged.connect(self._from_spin)
        if slider is not None:
            slider.valueChanged.connect(self._commit)
            slider.sliderReleased.connect(self._released)

    def load(self, values):
        if not values:
            return
        value = max(self.minimum, min(self.maximum, values[0]))
        self.is_mixed = mixed(values)
        widgets = [self.spin] + ([self.slider] if self.slider is not None else [])
        with blocked(*widgets):
            self.spin.setRange(self.sentinel if self.is_mixed else self.minimum, self.maximum)
            self.spin.setSpecialValueText('Mixed' if self.is_mixed else '')
            self.spin.setValue(self.sentinel if self.is_mixed else value)
            if self.slider is not None:
                self.slider.setValue(int(value))

    def _from_spin(self, value):
        if value >= self.minimum:
            self._commit(value)

    def _released(self):
        if self.is_mixed:
            self._commit(self.slider.value())

    def _commit(self, value):
        if value < self.minimum:
            return
        self.load([value])
        self.callback(value)


def load_check(check, values):
    with blocked(check):
        check.setTristate(mixed(values))
        if mixed(values):
            check.setCheckState(Qt.CheckState.PartiallyChecked)
        else:
            check.setChecked(bool(values and values[0]))


def check_value(state):
    value = getattr(state, 'value', state)
    partial = getattr(Qt.CheckState.PartiallyChecked, 'value', Qt.CheckState.PartiallyChecked)
    checked = getattr(Qt.CheckState.Checked, 'value', Qt.CheckState.Checked)
    return None if value == partial else value == checked


def load_combo(combo, values):
    with blocked(combo):
        if mixed(values):
            combo.setPlaceholderText('Mixed')
            combo.setCurrentIndex(-1)
        elif values:
            index = combo.findText(str(values[0]))
            combo.setCurrentIndex(index if index >= 0 else 0)
