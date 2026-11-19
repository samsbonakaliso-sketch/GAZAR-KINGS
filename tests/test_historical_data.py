import hashlib

import pytest

from gazar.event_intelligence import MarketEvent
from gazar.historical_data import (
    HistoricalCostModel,
    HistoricalCostObservation,
    HistoricalEventCoverage,
    HistoricalEventRecord,
    import_historical_csv_dataset,
)
from gazar.mt5_data import CandleStore, REQUIRED_TIMEFRAMES, TIMEFRAME_SECONDS


def _csv_files(tmp_path, *, override=None):
    files = {}
    base = (1_700_000_000 // 86_400) * 86_400
    for timeframe in REQUIRED_TIMEFRAMES:
        step = TIMEFRAME_SECONDS[timeframe]
        contents = (
            "time,open,high,low,close,volume,closed\n"
            f"{base},100,101,99,100.5,10,true\n"
            f"{base + step},100.5,102,100,101.5,12,true\n"
        )
        if override and timeframe in override:
            contents = override[timeframe]
        path = tmp_path / f"{timeframe}.csv"
        path.write_text(contents, encoding="utf-8")
        files[timeframe] = path
    return files


def _import(tmp_path, files, *, dataset_id="dataset-1", provider="Provider A"):
    return import_historical_csv_dataset(
        files=files,
        store=CandleStore(tmp_path / "market.db"),
        dataset_id=dataset_id,
        provider=provider,
        broker="Broker A",
        requested_symbol="XAUUSD",
        instrument="XAUUSDm",
        symbol_mapping="XAUUSD=XAUUSDm",
        retrieved_at_utc=1_700_100_000,
        source_verification="PROVIDER_VERIFIED",
        verification_evidence="provider-manifest:sha256:example",
        source_verifier=lambda manifest: bool(manifest["source_file_sha256"]),
    )


def test_historical_csv_import_records_provenance_and_requires_provider_evidence(tmp_path):
    files = _csv_files(tmp_path)
    store = CandleStore(tmp_path / "store.db")
    dataset = import_historical_csv_dataset(
        files=files,
        store=store,
        dataset_id="gold-history",
        provider="Provider A",
        broker="Broker A",
        requested_symbol="XAUUSD",
        instrument="XAUUSDm",
        symbol_mapping="XAUUSD=XAUUSDm",
        retrieved_at_utc=1_700_100_000,
        source_verification="PROVIDER_VERIFIED",
        verification_evidence="provider-manifest:sha256:example",
        source_verifier=lambda manifest: bool(manifest["source_file_sha256"]),
    )

    candles, provenance = store.load_historical("XAUUSDm", "M5")
    assert len(candles) == 2
    assert provenance["provider"] == "Provider A"
    assert provenance["broker"] == "Broker A"
    assert provenance["symbol_mapping"] == "XAUUSD=XAUUSDm"
    assert len(provenance["source_file_sha256"]) == 64
    assert dataset.validation_eligible is True
    assert dataset.to_report()["candles"]["D1"]["closed"] is True


def test_unverified_source_is_preserved_but_never_validation_eligible(tmp_path):
    files = _csv_files(tmp_path)
    dataset = import_historical_csv_dataset(
        files=files,
        store=CandleStore(tmp_path / "store.db"),
        dataset_id="unverified",
        provider="Unknown export",
        broker="Broker A",
        requested_symbol="XAUUSD",
        instrument="XAUUSDm",
        symbol_mapping="XAUUSD=XAUUSDm",
        retrieved_at_utc=1_700_100_000,
    )

    assert dataset.persisted is True
    assert dataset.validation_eligible is False
    assert dataset.to_report()["source_verification"] == "UNVERIFIED"


def test_import_rejects_missing_timeframes_and_provider_claim_without_evidence(tmp_path):
    files = _csv_files(tmp_path)
    kwargs = dict(
        files=files,
        store=CandleStore(tmp_path / "store.db"),
        dataset_id="invalid",
        provider="Provider A",
        broker="Broker A",
        requested_symbol="XAUUSD",
        instrument="XAUUSDm",
        symbol_mapping="XAUUSD=XAUUSDm",
        retrieved_at_utc=1_700_100_000,
        source_verification="PROVIDER_VERIFIED",
    )
    with pytest.raises(ValueError, match="evidence reference"):
        import_historical_csv_dataset(**kwargs)
    with pytest.raises(ValueError, match="trusted source_verifier"):
        import_historical_csv_dataset(**{
            **kwargs,
            "verification_evidence": "manifest-reference",
        })
    with pytest.raises(ValueError, match="rejected"):
        import_historical_csv_dataset(**{
            **kwargs,
            "verification_evidence": "manifest-reference",
            "source_verifier": lambda manifest: False,
        })
    with pytest.raises(ValueError, match="exactly D1/H4/H1/M15/M5"):
        import_historical_csv_dataset(**{**kwargs, "files": {"M5": files["M5"]}})


def test_duplicate_or_forming_candles_are_reported_and_not_persisted(tmp_path):
    base = (1_700_000_000 // 86_400) * 86_400
    files = _csv_files(tmp_path, override={
        "M5": (
            "time,open,high,low,close,volume,closed\n"
            f"{base},100,101,99,100.5,10,true\n"
            f"{base},100.5,102,100,101.5,12,true\n"
            f"{base + 300},101,102,100,101.5,12,false\n"
        ),
    })
    dataset = _import(tmp_path, files)

    quality = dataset.quality["M5"]
    assert quality.status == "INCOMPLETE"
    assert quality.duplicate_timestamps == (base,)
    assert quality.forming_candle_rows == (4,)
    assert dataset.persisted is False
    assert dataset.validation_eligible is False


def test_gaps_and_out_of_order_timestamps_are_reported(tmp_path):
    base = (1_700_000_000 // 86_400) * 86_400
    files = _csv_files(tmp_path, override={
        "M5": (
            "time,open,high,low,close,volume,closed\n"
            f"{base + 600},100,101,99,100.5,10,true\n"
            f"{base},100.5,102,100,101.5,12,true\n"
        ),
    })
    dataset = _import(tmp_path, files)

    quality = dataset.quality["M5"]
    assert quality.out_of_order is True
    assert quality.missing_intervals == ((base, base + 600, 1),)
    assert "OUT_OF_ORDER_CANDLE_TIMESTAMPS" in quality.warnings
    assert dataset.validation_eligible is False


def test_store_rejects_overlapping_different_sources_and_mixed_dataset_reads(tmp_path):
    files = _csv_files(tmp_path)
    store = CandleStore(tmp_path / "store.db")
    import_historical_csv_dataset(
        files=files,
        store=store,
        dataset_id="dataset-1",
        provider="Provider A",
        broker="Broker A",
        requested_symbol="XAUUSD",
        instrument="XAUUSDm",
        symbol_mapping="XAUUSD=XAUUSDm",
        retrieved_at_utc=1_700_100_000,
        source_verification="PROVIDER_VERIFIED",
        verification_evidence="manifest-ref",
        source_verifier=lambda manifest: bool(manifest["source_file_sha256"]),
    )
    base = (1_700_000_000 // 86_400) * 86_400
    provenance = {
        "provider": "Provider B",
        "broker": "Broker A",
        "instrument": "XAUUSDM",
        "symbol_mapping": "XAUUSD=XAUUSDm",
        "timeframe": "M5",
        "retrieved_at_utc": 1_700_100_000,
        "closed": True,
        "source_file_sha256": hashlib.sha256(b"other").hexdigest(),
    }
    from gazar.mt5_data import Candle

    with pytest.raises(ValueError, match="different source provenance"):
        store.save_historical(
            "XAUUSDm", "M5", [Candle(base, 100, 101, 99, 100.5, 10)],
            dataset_id="other:M5", provenance=provenance,
        )

    provenance["provider"] = "Provider A"
    provenance["source_file_sha256"] = hashlib.sha256(b"new-segment").hexdigest()
    store.save_historical(
        "XAUUSDm", "M5", [Candle(base + 600, 100, 101, 99, 100.5, 10)],
        dataset_id="other-segment:M5", provenance=provenance,
    )
    with pytest.raises(ValueError, match="multiple provenance datasets"):
        store.load_historical("XAUUSDm", "M5")


def test_historical_cost_and_event_inputs_validate_provenance_and_point_in_time():
    observation = HistoricalCostObservation(1_700_000_000, 0.1, 0.02, 0.01, 0.005)
    costs = HistoricalCostModel(
        model_id="broker-costs",
        provider="Broker statement",
        broker="Broker A",
        instrument="XAUUSDm",
        evidence_reference="statement-id-42",
        source_manifest_sha256=hashlib.sha256(b"cost-manifest").hexdigest(),
        observations={observation.timestamp: observation},
    )
    event_time = 1_700_000_100
    record = HistoricalEventRecord(
        MarketEvent(
            "event-1", "ECONOMIC", "HIGH", event_time,
            event_type="INFLATION_RELEASE", source="Official source",
        ),
        available_at_utc=event_time + 10,
    )
    coverage = HistoricalEventCoverage(
        provider="Provider Events",
        source_manifest_sha256=hashlib.sha256(b"manifest").hexdigest(),
        covered_from_utc=event_time,
        covered_through_utc=event_time + 100,
        records=(record,),
        feed_snapshot_timestamps=(event_time + 20,),
    )

    assert costs.covers([observation.timestamp], broker="Broker A", instrument="XAUUSDm")
    assert coverage.events_available_at(event_time + 5) == ()
    assert coverage.events_available_at(event_time + 15) == (record.event,)
    assert coverage.latest_feed_snapshot(event_time + 10) is None
