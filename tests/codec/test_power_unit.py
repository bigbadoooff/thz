"""Tests for the W / kW detection of the pxxFB power readings."""

import struct
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.thz.power_unit import (
    PowerUnitDetector,
    power_fields,
)
from custom_components.thz.register_maps.register_map_manager import (
    RegisterMapManager,
)

QC = "actualPower_Qc"
PEL = "actualPower_Pel"
# Byte layout of the power fields on 5.39 (pxxFB, nibble offsets 94 / 102).
FIELDS = {QC: (47, 4, 1.0), PEL: (51, 4, 1.0)}

# pxxFB response of an LWZ 404 on 5.39 (issue #293): Qc 8122.92 W, Pel 1.844 kW.
ISSUE_293_FRAME = bytes.fromhex(
    "f5fbfda800380179012202e201c0fda8fda8005d01336008110000000002bc000000"
    "000014004100000000017105c245fdd75b3fec083206250080016500000120016a00"
    "06ffe80142000000000e86"
)


def _store(stored=None):
    store = MagicMock()
    store.async_load = AsyncMock(return_value=stored)
    return store


def _frame(qc: float, pel: float) -> bytes:
    payload = bytearray(60)
    payload[47:51] = struct.pack(">f", qc)
    payload[51:55] = struct.pack(">f", pel)
    return bytes(payload)


def _feed_pel(detector: PowerUnitDetector, values) -> None:
    for value in values:
        detector.observe(_frame(0.0, value))


class TestPowerFields:
    def test_539_detects_both_fields(self):
        assert power_fields(RegisterMapManager("539")) == FIELDS

    def test_439_keeps_its_fixed_kw_factor(self):
        assert power_fields(RegisterMapManager("439")) == {}

    def test_206_has_no_float_power_fields(self):
        assert power_fields(RegisterMapManager("206")) == {}


class TestDetection:
    def test_unknown_unit_is_not_scaled(self):
        detector = PowerUnitDetector(_store(), FIELDS)
        assert detector.unit(PEL) == "auto"
        assert detector.scale(PEL, 1.844) == 1.844

    def test_issue_293_pel_in_kw_qc_in_w(self):
        detector = PowerUnitDetector(_store(), FIELDS)
        for _ in range(3):
            detector.observe(ISSUE_293_FRAME)
        assert detector.unit(PEL) == "kw"
        assert detector.unit(QC) == "w"
        assert detector.scale(PEL, 1.844) == 1844.0
        assert detector.scale(QC, 8122.919) == 8122.919

    def test_issue_295_transitions_never_scale(self):
        # THZ 504 on 7.59: compressor start / stop readings in W (issue #295).
        detector = PowerUnitDetector(_store(), FIELDS)
        _feed_pel(
            detector,
            [1907, 17.033, 0.0, -6.159, 37.797, 279.6, -6.159, 4.83, 323.5],
        )
        assert detector.unit(PEL) == "auto"
        _feed_pel(detector, [312.5, 318.0, 320.1])
        assert detector.unit(PEL) == "w"
        _feed_pel(detector, [4.83, 4.83, 4.83, 17.033])
        assert detector.unit(PEL) == "w"
        assert detector.scale(PEL, 17.033) == 17.033

    def test_negative_values_are_never_scaled(self):
        detector = PowerUnitDetector(_store(), FIELDS, {PEL: "kw"})
        assert detector.scale(PEL, -6.159) == -6.159
        assert detector.scale(PEL, 0.0) == 0.0

    def test_zero_and_negative_break_a_kw_streak(self):
        detector = PowerUnitDetector(_store(), FIELDS)
        _feed_pel(detector, [4.83, 0.0, 17.0, -6.159, 37.8])
        assert detector.unit(PEL) == "auto"

    @pytest.mark.asyncio
    async def test_large_readings_correct_a_kw_detection(self):
        detector = PowerUnitDetector(_store({PEL: "kw"}), FIELDS)
        await detector.async_load()
        _feed_pel(detector, [1.8, 450.0, 460.0])
        assert detector.unit(PEL) == "kw"
        _feed_pel(detector, [470.0])
        assert detector.unit(PEL) == "w"

    def test_corrupted_huge_reading_is_no_evidence(self):
        detector = PowerUnitDetector(_store(), FIELDS)
        _feed_pel(detector, [1e9, 1e9, 1e9])
        assert detector.unit(PEL) == "auto"

    @pytest.mark.parametrize("payload", [None, b"", bytes(50)])
    def test_missing_or_short_payload_is_ignored(self, payload):
        detector = PowerUnitDetector(_store(), FIELDS)
        detector.observe(payload)
        assert detector.unit(QC) == "auto"

    def test_undecodable_field_is_ignored(self):
        detector = PowerUnitDetector(_store(), {PEL: (51, 2, 1.0)})
        detector.observe(_frame(0.0, 2.0))
        assert detector.unit(PEL) == "auto"

    def test_decision_is_saved(self):
        store = _store()
        detector = PowerUnitDetector(store, FIELDS)
        _feed_pel(detector, [2.0, 2.0, 2.0])
        data_func = store.async_delay_save.call_args.args[0]
        assert data_func() == {PEL: "kw"}


class TestOverrides:
    def test_override_replaces_detection(self):
        detector = PowerUnitDetector(_store(), FIELDS, {PEL: "w", QC: "auto"})
        _feed_pel(detector, [2.0, 2.0, 2.0])
        assert detector.unit(PEL) == "w"
        assert detector.scale(PEL, 2.0) == 2.0

    def test_unknown_override_values_are_auto(self):
        detector = PowerUnitDetector(_store(), FIELDS, {PEL: "mw", "other": "kw"})
        assert detector.unit(PEL) == "auto"

    def test_diagnostics(self):
        detector = PowerUnitDetector(_store(), FIELDS, {QC: "kw"})
        assert detector.fields == (QC, PEL)
        assert detector.diagnostics() == {
            QC: {"configured": "kw", "effective": "kw"},
            PEL: {"configured": "auto", "effective": "auto"},
        }


class TestStorage:
    @pytest.mark.asyncio
    async def test_load_restores_detected_units(self):
        store = _store({PEL: "kw", QC: "w", "other": "kw", "bad": 3})
        detector = PowerUnitDetector(store, FIELDS)
        await detector.async_load()
        assert detector.unit(PEL) == "kw"
        assert detector.unit(QC) == "w"
        store.async_delay_save.assert_not_called()

    @pytest.mark.asyncio
    async def test_override_drops_the_stored_detection(self):
        store = _store({PEL: "kw", QC: "w"})
        detector = PowerUnitDetector(store, FIELDS, {PEL: "w"})
        await detector.async_load()
        data_func = store.async_delay_save.call_args.args[0]
        assert data_func() == {QC: "w"}

    @pytest.mark.asyncio
    @pytest.mark.parametrize("stored", [None, ["kw"]])
    async def test_empty_or_invalid_storage(self, stored):
        detector = PowerUnitDetector(_store(stored), FIELDS)
        await detector.async_load()
        assert detector.unit(PEL) == "auto"

    @pytest.mark.asyncio
    async def test_unreadable_storage_is_logged(self, caplog):
        store = MagicMock()
        store.async_load = AsyncMock(side_effect=ValueError("broken"))
        detector = PowerUnitDetector(store, FIELDS)
        await detector.async_load()
        assert detector.unit(PEL) == "auto"
        assert "Could not load the detected power units" in caplog.text
