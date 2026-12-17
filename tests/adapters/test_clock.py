from outfit_planner.adapters.outbound.clock import SystemClock


def test_today_is_the_date_in_the_time_zone() -> None:
    # The two zones are 26 hours apart, so their dates differ at every moment.
    assert SystemClock("Pacific/Kiritimati").today() > SystemClock("Etc/GMT+12").today()
