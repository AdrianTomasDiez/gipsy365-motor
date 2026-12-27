from bet321.collectors.names import same_team


def test_tolerant_team_names():
    assert same_team("Atletico Madrid", "Atlético de Madrid")
    assert same_team("Deportivo Alaves", "Alavés")
    assert same_team("RC Deportivo de A Coruna", "Deportivo La Coruña")
    assert same_team("LA Clippers", "Los Angeles Clippers")
    assert not same_team("Real Madrid", "Real Sociedad")
    assert not same_team("Manchester City", "Manchester United")
