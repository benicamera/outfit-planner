import pytest

from outfit_planner.domain.curation.context import CurationContext
from outfit_planner.domain.errors import DomainError
from outfit_planner.domain.wardrobe import Formality
from tests.factories import DAY, appointment, weather


def test_rain_from_half_probability():
    assert weather(rain=0.5).is_rainy
    assert not weather(rain=0.49).is_rainy


def test_wind_lowers_felt_temperature():
    assert weather(10, 10, wind=30).felt_temperature_c == pytest.approx(8)
    assert weather(10, 10, wind=200).felt_temperature_c == pytest.approx(5)


def test_invalid_weather_is_rejected():
    with pytest.raises(DomainError):
        weather(min_c=20, max_c=10)


@pytest.mark.parametrize(("temp", "target"), [(30, 1), (25, 1), (18, 3), (11, 5), (-20, 10)])
def test_target_warmth_rises_as_it_gets_colder(temp, target):
    assert CurationContext(DAY, weather(temp, temp)).target_warmth == pytest.approx(target)


def test_required_formality_is_the_strictest_appointment():
    context = CurationContext(
        DAY,
        weather(),
        appointments=(
            appointment("gym", Formality.CASUAL),
            appointment("board meeting", Formality.BUSINESS),
        ),
    )
    assert context.required_formality is Formality.BUSINESS
    assert CurationContext(DAY, weather()).required_formality is Formality.CASUAL
