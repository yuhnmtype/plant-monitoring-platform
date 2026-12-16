"""Point-level metrics (criteria section 6) on hand-computed flags.

Grid: interval 15 minutes, times t(0)..t(9), incident [t(3), t(6)): t(3), t(4), t(5) are positive.
Every expected value is a literal written by hand.
"""

from datetime import datetime, timedelta, timezone

import pytest

from plantmon.evaluation.points import PointMetrics, point_metrics
from plantmon.sim.schedule import Incident

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
TIMES = [T0 + k * timedelta(minutes=15) for k in range(10)]
INCIDENT = Incident("c1", "fault", "validation", TIMES[3], TIMES[6])


@pytest.mark.parametrize(
    ("case", "alert_ks", "incidents", "expected"),
    [
        ("P1 mixed", [2, 4, 5, 8], [INCIDENT], PointMetrics(2, 2, 1, 0.5, 2 / 3, 4 / 7)),
        ("P2 alert at the exclusive end", [6], [INCIDENT], PointMetrics(0, 1, 3, 0.0, 0.0, 0.0)),
        ("P3 no alerts", [], [INCIDENT], PointMetrics(0, 0, 3, None, 0.0, 0.0)),
        ("P4 no alerts, no incidents", [], [], PointMetrics(0, 0, 0, None, None, None)),
        ("P5 alert, no incidents", [1], [], PointMetrics(0, 1, 0, 0.0, None, 0.0)),
    ],
)
def test_point_metrics(case, alert_ks, incidents, expected):
    alerts = [k in alert_ks for k in range(10)]
    assert point_metrics(TIMES, alerts, incidents) == expected, case


def test_p6_length_mismatch_is_refused():
    with pytest.raises(ValueError):
        point_metrics(TIMES, [False] * 9, [INCIDENT])
