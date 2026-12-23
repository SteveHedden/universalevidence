"""Direct tests for small helpers outside the three largest modules.

Like tests/test_small_helpers.py: values in, values out, no data needed.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from decimal import Decimal

import pytest

from api.routes import graph as graph_v1
import scripts.ctgov_results as ctgov_results
import scripts.fetch_isrctn as fetch_isrctn


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("rct", "rct"),
        (" RCT ", "rct"),
        ("Randomised controlled trial", "rct"),
        ("Non-randomized", "rct"),
        ("Quasi-experimental", "quasi_experimental"),
        ("quasi experimental", "quasi_experimental"),
        ("Observational cohort", "observational"),
        ("Systematic Review", "systematic_review"),
        ("systematic review of randomised trials", "rct"),
        ("unknown", "unknown"),
        ("case report", None),
        ("", None),
        (None, None),
    ],
)
def test_normalize_design(value, expected):
    # "Non-randomized" reading as a trial is today's behaviour, recorded
    # rather than endorsed: the word "random" is all that is looked for.
    assert graph_v1.normalize_design(value) == expected


def test_every_normalized_design_has_a_weight():
    for text in ("rct", "quasi", "observed", "systematic", "unknown"):
        assert graph_v1.normalize_design(text) in graph_v1.DESIGN_WEIGHTS


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("4.2", Decimal("4.2")),
        (" -3 ", Decimal("-3")),
        (7, Decimal("7")),
        ("1,200", None),
        ("<5", None),
        ("NaN", None),
        ("about 4", None),
        ("", None),
        (None, None),
        (True, None),
    ],
)
def test_number_reads_plain_numbers_only(value, expected):
    assert ctgov_results.number(value) == expected


TRIAL = ET.fromstring(
    """
    <trial xmlns="http://www.67bricks.com/isrctn">
      <isrctn>12345678</isrctn>
      <conditions>
        <condition><description> Malaria </description></condition>
        <condition><description>Malaria</description></condition>
        <condition><description>Anaemia</description><diseaseClass1>Blood</diseaseClass1></condition>
        <condition><description>   </description></condition>
      </conditions>
      <interventions>
        <intervention>
          <description>Bed nets given to households</description>
          <drugNames>Artemether</drugNames>
        </intervention>
        <intervention>
          <description>Bed nets given to households</description>
          <drugNames> Artemether </drugNames>
          <drugNames>Lumefantrine</drugNames>
        </intervention>
      </interventions>
    </trial>
    """
)


def test_isrctn_descriptions_are_trimmed_and_listed_once_in_order():
    assert fetch_isrctn.extract_condition_descriptions(TRIAL) == ["Malaria", "Anaemia"]
    assert fetch_isrctn.extract_intervention_descriptions(TRIAL) == ["Bed nets given to households"]
    assert fetch_isrctn.extract_drug_names(TRIAL) == ["Artemether", "Lumefantrine"]


def test_xml_texts_matches_tag_names_whatever_the_case_or_namespace():
    assert fetch_isrctn.xml_texts(TRIAL, "DRUGNAMES", "isrctn") == [
        "12345678",
        "Artemether",
        "Lumefantrine",
    ]
    assert fetch_isrctn.xml_texts(TRIAL, "absent") == []


def test_trial_elements_finds_trials_with_an_identifier():
    wrapped = ET.fromstring(
        "<allTrials><fullTrial><trial><isrctn>1</isrctn></trial></fullTrial>"
        "<fullTrial><trial><title>No identifier</title></trial></fullTrial></allTrials>"
    )
    found = fetch_isrctn.trial_elements(wrapped)
    assert [fetch_isrctn.xml_text(node, "isrctn") for node in found] == ["1"]
    assert fetch_isrctn.trial_elements(ET.fromstring("<other><isrctn>2</isrctn></other>"))[0].tag == "other"
    assert fetch_isrctn.trial_elements(ET.fromstring("<other><title>none</title></other>")) == []
