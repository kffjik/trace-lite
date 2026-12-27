"""Правила риска TRACE Lite. Запуск: python risk.py transactions.csv -> results.csv"""
import sys
import pandas as pd
import networkx as nx

COLS = ["transaction_id", "timestamp", "sender_account", "receiver_account",
        "amount", "channel", "city", "sender_account_age_days"]
W = {"amount": 45, "night": 25, "burst": 35, "new": 30, "transit": 45,
     "fanin": 35, "threshold": 25, "cycle": 50}

def load(src):
    df = pd.read_csv(src)
    miss = [c for c in COLS if c not in df.columns]
    if miss:
        raise ValueError("Нет колонок: " + ", ".join(miss))
    df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
    for c in ["amount", "sender_account_age_days"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    bad = df[COLS].isna().any(axis=1)
    if bad.any():
        raise ValueError(f"Пустые или неверные значения в {bad.sum()} строках, первая: {bad.idxmax() + 2}")
    return df

def score(df):
    df = df.sort_values("timestamp").reset_index(drop=True)
    hits = [dict() for _ in range(len(df))]
    def add(i, key, text):
        hits[i].setdefault(key, text)
    by_s = {k: g for k, g in df.groupby("sender_account")}
    by_r = {k: g for k, g in df.groupby("receiver_account")}
    big = df.amount.quantile(0.9)
    links = []
    for i, t in df.iterrows():
        mine = by_s[t.sender_account]
        other = mine.amount.drop(i)
        if len(other) >= 3 and t.amount >= 5 * other.median():
            add(i, "amount", f"сумма в {t.amount / other.median():.0f} раз выше обычной для счёта")
        if t.timestamp.hour < 5:
            add(i, "night", f"перевод в {t.timestamp:%H:%M} ночи")
        win = mine[(mine.timestamp <= t.timestamp) & (mine.timestamp >= t.timestamp - pd.Timedelta("10min"))]
        if len(win) >= 4:
            for j in win.index:
                add(j, "burst", f"серия из {len(win)} переводов за 10 минут")
        if t.sender_account_age_days < 30 and t.amount >= big:
            add(i, "new", f"новый счёт ({t.sender_account_age_days:.0f} дн.) отправляет крупную сумму")
        inc = by_r.get(t.sender_account)
        if inc is not None:
            m = inc[(inc.timestamp < t.timestamp) & (inc.timestamp >= t.timestamp - pd.Timedelta("1h"))
                    & (inc.amount * 0.8 <= t.amount) & (t.amount <= inc.amount * 1.02) & (inc.amount >= df.amount.median())]
            if len(m):
                j = m.index[-1]
                links.append((j, i))
                add(i, "transit", "транзит: деньги ушли дальше в течение часа после получения")
                add(j, "transit", "получатель переслал эти деньги дальше в течение часа")
        rec = by_r[t.receiver_account]
        day = rec[(rec.timestamp <= t.timestamp) & (rec.timestamp >= t.timestamp - pd.Timedelta("24h"))]
        n = day.sender_account.nunique()
        if n >= 5:
            for j in day.index:
                add(j, "fanin", f"получатель собрал деньги от {n} отправителей за сутки")
        if any(lim * 0.97 <= t.amount < lim for lim in (50000, 100000, 500000, 1000000)):
            add(i, "threshold", f"сумма {t.amount:,.0f} ₸ чуть ниже круглого порога")
    # Свой признак: деньги по кругу A -> B -> C -> A за 48 часов
    def walk(path):
        first, last = df.loc[path[0]], df.loc[path[-1]]
        nxt = by_s.get(last.receiver_account)
        if nxt is None:
            return
        nxt = nxt[(nxt.timestamp > last.timestamp) & (nxt.timestamp <= first.timestamp + pd.Timedelta("48h"))
                  & (nxt.amount >= first.amount * 0.7) & (nxt.amount <= first.amount * 1.1)]
        for j, t in nxt.iterrows():
            if t.receiver_account == first.sender_account and len(path) >= 2:
                for k in path + [j]:
                    add(k, "cycle", f"деньги вернулись по кругу через {len(path) + 1} перевода")
            elif len(path) < 4:
                walk(path + [j])
    for i in df.index[df.amount >= df.amount.median()]:
        walk([i])
    df["risk_score"] = [min(100, 3 + sum(W[k] for k in h)) for h in hits]
    df["reasons"] = ["; ".join(h[k] for k in sorted(h, key=lambda k: -W[k])[:3]) or "явных признаков нет" for h in hits]
    df["level"] = df.risk_score.map(level)
    # цепочки посредников из связок «получил -> переслал»
    g = nx.DiGraph(links)
    chains, used = [], set()
    for s in sorted((n for n in g if g.in_degree(n) == 0)):
        path = nx.dag_longest_path(g.subgraph(nx.descendants(g, s) | {s}))
        if len(path) >= 2 and not used & set(path):
            used |= set(path)
            chains.append([df.sender_account[path[0]]] + [df.receiver_account[k] for k in path])
    return df, sorted(chains, key=len, reverse=True)

def level(s):
    return "высокий" if s >= 70 else "средний" if s >= 40 else "низкий"

def accounts(df):
    long = pd.concat([df.assign(account=df.sender_account), df.assign(account=df.receiver_account)])
    top = long.sort_values("risk_score", ascending=False).drop_duplicates("account")
    return top[["account", "risk_score", "level", "reasons"]].reset_index(drop=True)

def results(df):
    return df[["transaction_id", "risk_score"]].sort_values("transaction_id").to_csv(index=False)

if __name__ == "__main__":
    out, chains = score(load(sys.argv[1]))
    open("results.csv", "w").write(results(out))
    print("Строк:", len(out), "| подозрительных:", (out.risk_score >= 70).sum(), "| цепочек:", len(chains))
