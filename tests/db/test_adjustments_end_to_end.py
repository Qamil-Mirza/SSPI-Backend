"""An outlier rule through PostgreSQL: the scores use the adjusted value, the
stored observation keeps the source value, and the adjustment survives the
round trip into query(include_inputs=True)."""

import dataclasses
import json
from pathlib import Path

from sspi import SSPI
from sspi.adjustments import Cap
from sspi.db import Repository
from sspi.indicators import registry, run_indicator
from sspi.ingestion.unsdg import normalize_unsdg_dataset
from sspi.metadata import MetadataCatalog

FIXTURES = Path(__file__).parents[1] / "fixtures" / "unsdg"
PAYLOADS = {
    "14.5.1": json.loads((FIXTURES / "14_5_1_sample.json").read_text())["data"],
    "15.1.2": json.loads((FIXTURES / "15_1_2_sample.json").read_text())["data"],
}


class CappedRegistry:
    """BIODIV with an (illustrative) cap on marine coverage at 10 percent."""

    @staticmethod
    def get(code):
        definition = registry.get(code)
        return dataclasses.replace(definition, observation_adjustments=(Cap("UNSDG_MARINE", "BIODIV-99", upper=10),))


def test_an_adjusted_input_is_scored_stored_and_shown(db):
    catalog = MetadataCatalog.load()
    with db.transaction() as session:
        for dataset in catalog.dataset_dependencies("BIODIV"):
            Repository(session).replace_dataset(dataset.code, normalize_unsdg_dataset(dataset, PAYLOADS[dataset.source.query_code]).observations)

    run_indicator("BIODIV", db, registry=CappedRegistry)

    with SSPI(database=db) as sspi:
        source = sspi.query(datasets=["UNSDG_MARINE"], countries=["MYS"], years=(2020, 2020))
        scores = sspi.query(indicators=["BIODIV"], countries=["MYS"], years=(2020, 2020), include_inputs=True)
    assert source["value"].item() == 19.70109  # the stored observation is the source value

    marine = next(i for i in scores["inputs"][0] if i["dataset_code"] == "UNSDG_MARINE")
    assert (marine["value"], marine["adjusted_by"], marine["imputed"]) == (10.0, ("BIODIV-99",), False)
    assert all(i["adjusted_by"] == () for i in scores["inputs"][0] if i["dataset_code"] != "UNSDG_MARINE")

    with db.transaction() as session:
        (stored,) = [s for s in Repository(session).get_scores(indicator_codes=["BIODIV"]) if (s.country_code, s.year) == ("MYS", 2020)]
    (stored_marine,) = [o for o in stored.inputs if o.dataset_code == "UNSDG_MARINE"]
    assert stored_marine.provenance["original_value"] == 19.70109 and stored_marine.provenance["adjusted_by"] == ["BIODIV-99"]
