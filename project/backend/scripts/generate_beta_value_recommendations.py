"""Generate Beta Value after-close recommendations."""

from app.strategy.beta_value_recommender import refresh_beta_value_recommendations, get_beta_value_recommendations


def main() -> dict:
    status = refresh_beta_value_recommendations(trigger="manual_script")
    payload = get_beta_value_recommendations()
    print(status.get("message", status))
    primary = payload.get("validation", {}).get("primary_filter", {})
    tactical = payload.get("validation", {}).get("tactical_plan", {})
    if primary:
        print(
            "Primary validation: "
            f"win={primary.get('win_rate')}% avg={primary.get('avg_return')}% "
            f"trades={primary.get('trade_count')} hold={primary.get('hold_days')}"
        )
    if tactical:
        print(
            "Tactical validation: "
            f"win={tactical.get('win_rate')}% avg={tactical.get('avg_return')}% "
            f"trades={tactical.get('trade_count')} hold={tactical.get('hold_days')}"
        )
    for item in payload.get("recommendations", [])[:8]:
        print(
            f"{item['rank']:>2}. {item['code']} {item['name']} "
            f"{item['mode']} {item.get('setup')} score={item['score']} "
            f"buy={item['buy_low']}-{item['buy_high']} stop={item['stop_price']} target={item['target_price']}"
        )
    return status


if __name__ == "__main__":
    main()
