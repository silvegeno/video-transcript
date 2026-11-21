from tools.evaluate_speaker_matching import DEFAULT_PAIR, evaluate


def test_evaluator_runs_all_thresholds_on_saved_artifacts():
    rows = evaluate([DEFAULT_PAIR])
    assert [row['mode'] for row in rows] == [
        'границы', 'голос 0.2', 'голос 0.3', 'голос 0.4',
        'голос 0.5', 'голос 0.6', 'голос 0.7']
    assert rows[0]['labels'] == 14
    assert [row['labels'] for row in rows[1:]] == [12, 7, 6, 5, 5, 5]
    assert all(row['unmatched'] == 18 for row in rows)
    assert [(round(row['purity'] * 100), round(row['completeness'] * 100)) for row in rows] == [
        (94, 52), (79, 54), (72, 54), (72, 69), (72, 78), (72, 78), (72, 78)]
