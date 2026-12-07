"""
ore.py -- genera il consuntivo di uno sprint del Piano di Progetto leggendo
le ore effettive dal GitHub Project e i dati fissi da pianificazione.toml.

Modello adottato dal gruppo: sulle issue si registrano SOLO le ore effettive
(campo "Ore effettive") e il ruolo in cui sono state svolte (campo "Ruolo").
Il riferimento è il preventivo della candidatura: ore per ruolo del gruppo
(sezione [ruoli]) e 95 ore per membro (sezione [impegno]).

Per lo sprint N scrive, nella cartella indicata in [uscita]:
  sprint_N_consuntivo.tex  attività svolte, ore e costi dello sprint,
                           avanzamento per ruolo e tendenza, ore per membro,
                           Burndown di progetto;
  sprint_N_burndown.csv    dati del Burndown (richiede pgfplots nel documento).
I file si possono rigenerare quante volte serve: vengono sovrascritti.

Requisiti: Python 3.11+ e GitHub CLI (`gh`) autenticato con lo scope
"read:project" (gh auth refresh -s read:project).

Uso, dalla radice del repository:
    python .github/scripts/ore/ore.py 3
    python .github/scripts/ore/ore.py 3 --uscita esempio_ore
"""
import argparse
import json
import re
import os
import shutil
import subprocess
import sys
import tomllib
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

QUI = Path(__file__).parent
# Percorso del CSV del Burndown visto dal documento che compila (nel Piano di
# Progetto i file generati stanno in chapter/generati/)
PERCORSO_CSV = "chapter/generati"

QUERY = """
query($org: String!, $num: Int!, $campo: String!, $dopo: String) {
  organization(login: $org) {
    projectV2(number: $num) {
      field(name: $campo) {
        ... on ProjectV2IterationField {
          configuration {
            iterations { title startDate duration }
            completedIterations { title startDate duration }
          }
        }
      }
      views(first: 50) { nodes { name filter } }
      items(first: 100, after: $dopo) {
        pageInfo { hasNextPage endCursor }
        nodes {
          content {
            ... on Issue { number title assignees(first: 10) { nodes { login } } }
          }
          fieldValues(first: 30) {
            nodes {
              ... on ProjectV2ItemFieldIterationValue { title field { ... on ProjectV2FieldCommon { name } } }
              ... on ProjectV2ItemFieldSingleSelectValue { name field { ... on ProjectV2FieldCommon { name } } }
              ... on ProjectV2ItemFieldNumberValue { number field { ... on ProjectV2FieldCommon { name } } }
            }
          }
        }
      }
    }
  }
}
"""


# ============================ LETTURA DATI ============================

def trova_gh():
    for candidato in (os.environ.get("GH"), shutil.which("gh"),
                      r"C:\Program Files\GitHub CLI\gh.exe"):
        if candidato and Path(candidato).exists():
            return candidato
    sys.exit("GitHub CLI (gh) non trovato: installalo o indica il percorso nella variabile GH.")


def interroga(gh, org, num, campo_sprint, dopo=None):
    comando = [gh, "api", "graphql", "-f", f"query={QUERY}", "-F", f"org={org}",
               "-F", f"num={num}", "-F", f"campo={campo_sprint}"]
    if dopo:
        comando += ["-F", f"dopo={dopo}"]
    r = subprocess.run(comando, capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        sys.exit(f"Errore nella lettura del Project:\n{r.stderr}")
    return json.loads(r.stdout)["data"]["organization"]["projectV2"]


def leggi_project(conf):
    gh = trova_gh()
    p, campi = conf["project"], conf["campi"]
    sprint, issue, dopo = {}, [], None
    while True:
        dati = interroga(gh, p["organizzazione"], p["numero"], campi["sprint"], dopo)
        if not sprint:
            c = dati["field"]["configuration"]
            for it in c["iterations"] + c["completedIterations"]:
                n = int(it["title"].split()[-1])  # "Sprint 3" -> 3
                inizio = date.fromisoformat(it["startDate"])
                sprint[n] = (inizio, inizio + timedelta(days=it["duration"] - 1))
        for nodo in dati["items"]["nodes"]:
            cont = nodo["content"]
            if not cont or "number" not in cont:  # bozze e pull request
                continue
            valori = {}
            for v in nodo["fieldValues"]["nodes"]:
                if v:
                    valori[v["field"]["name"]] = v.get("title") or v.get("name") or v.get("number")
            issue.append({
                "numero": cont["number"], "titolo": cont["title"],
                "assegnatari": [a["login"] for a in cont["assignees"]["nodes"]],
                "sprint": valori.get(campi["sprint"]), "ruolo": valori.get(campi["ruolo"]),
                "ore": valori.get(campi["ore_effettive"]),
                "valori": valori,
            })
        pagine = dati["items"]["pageInfo"]
        if not pagine["hasNextPage"]:
            break
        dopo = pagine["endCursor"]
    # Vista facoltativa ([project] vista): si contano solo le issue del suo filtro
    nome_vista = p.get("vista")
    if nome_vista:
        viste = {v["name"]: v["filter"] or "" for v in dati["views"]["nodes"]}
        if nome_vista not in viste:
            sys.exit(f"La vista '{nome_vista}' non esiste nel Project (viste: {', '.join(viste)}).")
        noti = {k for i in issue for k in i["valori"]}
        rispetta = filtro_vista(viste[nome_vista], noti)
        issue = [i for i in issue if rispetta(i)]
        print(f"Vista '{nome_vista}' (filtro: {viste[nome_vista] or 'nessuno'}): {len(issue)} issue")
    return sprint, issue


def filtro_vista(testo, campi_noti):
    """Traduce il filtro di una vista del Project in una funzione issue -> bool.
    Gestisce solo i filtri sui campi: campo:valore (anche "tra virgolette" e
    con più valori separati da virgola), -campo:valore, no:campo, has:campo,
    assignee:login. Per il resto si ferma, invece di contare issue sbagliate."""
    def chiave(nome):
        return nome.lower().replace(" ", "-")

    condizioni = []
    for neg, qual, val in re.findall(r'(-?)([\w-]+):("[^"]*"|\S+)', testo):
        valori = [v.strip('"').lower() for v in re.findall(r'"[^"]*"|[^,]+', val)]
        condizioni.append((neg == "-", qual.lower(), valori))
    resto = re.sub(r'-?[\w-]+:("[^"]*"|\S+)', "", testo).strip()
    noti = {chiave(c) for c in campi_noti} | {"assignee", "no", "has"}
    if resto or any(q not in noti or any(v.startswith("@") for v in vv) for _, q, vv in condizioni):
        sys.exit(f"Filtro della vista non gestito dallo script: {testo}")

    def rispetta(i):
        campi = {chiave(k): str(v).lower() for k, v in i["valori"].items()}
        for neg, qual, valori in condizioni:
            if qual == "assignee":
                ok = any(a.lower() in valori for a in i["assegnatari"])
            elif qual in ("no", "has"):
                presenti = [chiave(v) in campi for v in valori]
                ok = any(presenti) if qual == "has" else not all(presenti)
            else:
                ok = campi.get(qual) in valori
            if ok == neg:
                return False
        return True
    return rispetta


# ============================ FORMATTAZIONE ============================

def num(x):
    s = f"{x:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def euro(x):
    return num(x) + " \\texteuro"


def perc(x):
    return num(100 * x) + "\\%"


def grassetto(x):
    return f"\\textbf{{{x}}}"


def tex(s):
    for a, b in (("\\", "\\textbackslash{}"), ("&", "\\&"), ("%", "\\%"), ("$", "\\$"),
                 ("#", "\\#"), ("_", "\\_"), ("{", "\\{"), ("}", "\\}")):
        s = s.replace(a, b)
    return s


def tabella(colonne, intestazione, righe, didascalia, etichetta, legenda=""):
    t = ["\\begin{center}", "\t\\renewcommand{\\arraystretch}{1.3}", "\t\\small",
         f"\t\\begin{{tabular}}{{{colonne}}}", "\t\t\\hline", "\t\t\\rowcolor[gray]{0.88}",
         "\t\t" + " & ".join(grassetto(h) for h in intestazione) + " \\\\", "\t\t\\hline"]
    t += ["\t\t" + " & ".join(r) + " \\\\ \\hline" for r in righe]
    t += ["\t\\end{tabular}"]
    if legenda:
        t += [f"\t\\\\[2pt]{{\\footnotesize {legenda}}}"]
    t += [f"\t\\captionof{{table}}{{{didascalia}}}", f"\t\\label{{{etichetta}}}", "\\end{center}"]
    return "\n".join(t)


# ============================== PROGRAMMA ==============================

def main():
    arg = argparse.ArgumentParser(description="Genera il consuntivo di uno sprint.")
    arg.add_argument("sprint", type=int, help="numero dello sprint")
    arg.add_argument("--uscita", help="cartella di uscita (predefinita: [uscita] di pianificazione.toml)")
    a = arg.parse_args()
    N = a.sprint
    sys.stdout.reconfigure(encoding="utf-8")

    conf = tomllib.loads((QUI / "pianificazione.toml").read_text(encoding="utf-8"))
    RUOLI = [(nome, r["sigla"], r["tariffa"], r["ore_totali"]) for nome, r in conf["ruoli"].items()]
    SIGLA = {r: s for r, s, _, _ in RUOLI}
    TARIFFA = {r: t for r, _, t, _ in RUOLI}
    MEMBRI = conf["membri"]  # login -> nome
    ORE_MEMBRO = conf["impegno"]["ore_per_membro"]
    LEGENDA = ", ".join(f"{s} = {r}" for r, s, _, _ in RUOLI)
    uscita = Path(a.uscita or conf["uscita"]["cartella"])
    uscita.mkdir(parents=True, exist_ok=True)

    SPRINT, ISSUE = leggi_project(conf)
    if N not in SPRINT:
        sys.exit(f"Lo Sprint {N} non esiste nel Project (sprint trovati: {sorted(SPRINT)}).")
    ULTIMO = max(SPRINT)
    INIZIO_PROGETTO, FINE_PROGETTO = SPRINT[min(SPRINT)][0], SPRINT[ULTIMO][1]

    # --- Controllo e raccolta delle ore: (sprint, login, ruolo) -> ore
    avvisi = []
    ore = defaultdict(float)
    attivita = []  # issue dello sprint N
    for i in ISSUE:
        if not i["ore"]:
            continue
        rif = f"#{i['numero']} {i['titolo']}"
        if not i["sprint"]:
            avvisi.append(f"{rif}: ore senza Sprint, ignorata"); continue
        s = int(i["sprint"].split()[-1])
        if i["ruolo"] not in TARIFFA:
            avvisi.append(f"{rif}: Ruolo mancante o sconosciuto ({i['ruolo']}), ignorata"); continue
        if len(i["assegnatari"]) != 1:
            avvisi.append(f"{rif}: {len(i['assegnatari'])} assegnatari invece di 1, ignorata"); continue
        m = i["assegnatari"][0]
        if m not in MEMBRI:
            avvisi.append(f"{rif}: {m} non è in [membri], ignorata"); continue
        ore[(s, m, i["ruolo"])] += i["ore"]
        if s == N:
            attivita.append((i["numero"], i["titolo"], m, i["ruolo"], i["ore"]))

    # Ore provvisorie degli sprint non ricostruiti nel Project
    iniziali = conf.get("ore_iniziali", {})
    sprint_iniziali = iniziali.get("sprint", 2)
    for m, per_ruolo in iniziali.items():
        if m == "sprint":
            continue
        for r, h in per_ruolo.items():
            if m not in MEMBRI or r not in TARIFFA:
                avvisi.append(f"[ore_iniziali]: {m}/{r} sconosciuto, ignorato"); continue
            ore[(sprint_iniziali, m, r)] += h

    def cumulate(fino_a, m=None, r=None):
        return sum(h for (s, mm, rr), h in ore.items()
                   if s <= fino_a and (m is None or mm == m) and (r is None or rr == r))

    parti = ["% FILE GENERATO DA .github/scripts/ore/ore.py: non modificare a mano."]

    # 1. Attività svolte
    ordine_m = {m: k for k, m in enumerate(MEMBRI)}
    ordine_r = {r: k for k, (r, *_) in enumerate(RUOLI)}
    attivita.sort(key=lambda x: (ordine_m[x[2]], ordine_r[x[3]], x[0]))
    righe = [[f"\\#{n} {tex(t)}", MEMBRI[m], SIGLA[r], num(h)] for n, t, m, r, h in attivita]
    totale_sprint = sum(x[4] for x in attivita)
    righe.append([grassetto("Totale"), "", "", grassetto(num(totale_sprint))])
    parti += ["\\subparagraph{Attività svolte}",
              tabella("|p{6.5cm}|l|c|r|", ["Attività", "Membro", "Ruolo", "Ore"], righe,
                      f"Attività svolte nello Sprint {N}", f"tab:sprint_{N}_attivita", LEGENDA)]

    # 2. Ore e costi dello sprint per membro e ruolo
    righe, tot_ruolo = [], defaultdict(float)
    for m, nome in MEMBRI.items():
        riga, tot = [nome], 0
        for r, *_ in RUOLI:
            h = ore[(N, m, r)]
            riga.append(num(h) if h else "--"); tot += h; tot_ruolo[r] += h
        riga.append(grassetto(num(tot))); righe.append(riga)
    righe.append([grassetto("Ore")] + [grassetto(num(tot_ruolo[r])) for r, *_ in RUOLI]
                 + [grassetto(num(sum(tot_ruolo.values())))])
    righe.append([grassetto("Costo")] + [euro(tot_ruolo[r] * TARIFFA[r]) for r, *_ in RUOLI]
                 + [grassetto(euro(sum(tot_ruolo[r] * TARIFFA[r] for r in tot_ruolo)))])
    parti += ["\\subparagraph{Ore dello sprint}",
              tabella("|l|r|r|r|r|r|r|r|", ["Membro"] + [s for _, s, _, _ in RUOLI] + ["Totale"], righe,
                      f"Ore e costi per membro e ruolo nello Sprint {N}", f"tab:sprint_{N}_ore", LEGENDA)]

    # 3. Avanzamento rispetto al preventivo, per ruolo
    righe = []
    for r, s, t, o in RUOLI:
        usate = cumulate(N, r=r)
        righe.append([r, num(o), num(usate), num(o - usate), perc(usate / o), euro((o - usate) * t)])
    tot_prev = sum(o for *_, o in RUOLI)
    tot_usate = cumulate(N)
    costo_residuo = sum((o - cumulate(N, r=r)) * t for r, _, t, o in RUOLI)
    righe.append([grassetto("Totale"), grassetto(num(tot_prev)), grassetto(num(tot_usate)),
                  grassetto(num(tot_prev - tot_usate)), grassetto(perc(tot_usate / tot_prev)),
                  grassetto(euro(costo_residuo))])
    parti += ["\\subparagraph{Avanzamento rispetto al preventivo}",
              tabella("|l|r|r|r|r|r|", ["Ruolo", "Ore prev.", "Ore consumate", "Ore residue",
                                        "\\% consumata", "Costo residuo"], righe,
                      f"Avanzamento per ruolo al termine dello Sprint {N}", f"tab:sprint_{N}_avanzamento")]

    # Tendenza: tempo trascorso contro ore consumate, proiezione lineare
    giorni_tot = (FINE_PROGETTO - INIZIO_PROGETTO).days + 1
    quota_tempo = ((SPRINT[N][1] - INIZIO_PROGETTO).days + 1) / giorni_tot
    proiezione = tot_usate / quota_tempo
    parti += [
        f"Al termine dello Sprint {N} è trascorso il {perc(quota_tempo)} della durata del progetto "
        f"e sono state consumate {num(tot_usate)} ore, pari al {perc(tot_usate / tot_prev)} del preventivo. "
        f"Mantenendo il ritmo attuale, al termine del progetto il gruppo avrebbe svolto circa "
        f"{num(proiezione)} ore sulle {num(tot_prev)} preventivate"
        + (", con un ritardo da recuperare negli sprint successivi." if proiezione < tot_prev
           else ", con il rischio di superare il preventivo.")]

    # 4. Ore svolte da ciascun membro dall'inizio del progetto e residuo sulle 95
    righe, col = [], defaultdict(float)
    for m, nome in MEMBRI.items():
        riga, tot = [nome], 0
        for r, *_ in RUOLI:
            h = cumulate(N, m, r)
            riga.append(num(h) if h else "--"); tot += h; col[r] += h
        riga += [grassetto(num(tot)), num(ORE_MEMBRO - tot)]; righe.append(riga)
    righe.append([grassetto("Totale")] + [grassetto(num(col[r])) for r, *_ in RUOLI]
                 + [grassetto(num(tot_usate)), grassetto(num(ORE_MEMBRO * len(MEMBRI) - tot_usate))])
    parti += ["\\subparagraph{Ore per membro}",
              tabella("|l|r|r|r|r|r|r|r|r|", ["Membro"] + [s for _, s, _, _ in RUOLI] + ["Svolte", "Residue"],
                      righe, f"Ore svolte per membro e ruolo dall'inizio del progetto e ore residue "
                      f"sulle {ORE_MEMBRO} individuali, al termine dello Sprint {N}",
                      f"tab:sprint_{N}_ore_membro", LEGENDA)]

    # 5. Burndown di progetto
    csv = ["sprint,residue,ideale,proiezione"]
    media = tot_usate / N
    for s in range(0, ULTIMO + 1):
        g = 0 if s == 0 else (SPRINT[s][1] - INIZIO_PROGETTO).days + 1
        ideale = tot_prev * (1 - g / giorni_tot)
        residue = f"{tot_prev - cumulate(s):.2f}" if s <= N else "nan"
        proj = f"{max(tot_prev - media * s, 0):.2f}" if s >= N else "nan"
        csv.append(f"{s},{residue},{ideale:.2f},{proj}")
    (uscita / f"sprint_{N}_burndown.csv").write_text("\n".join(csv) + "\n", encoding="utf-8")
    f = f"{PERCORSO_CSV}/sprint_{N}_burndown.csv"
    parti += ["\\subparagraph{Burndown}",
              "\\begin{center}\n\\begin{tikzpicture}\n"
              "\\begin{axis}[width=0.9\\textwidth, height=6.5cm, xlabel={Sprint}, ylabel={Ore residue},"
              f" xmin=0, xmax={ULTIMO}, ymin=0, xtick={{0,...,{ULTIMO}}}, grid=major, legend pos=north east,"
              " unbounded coords=jump]\n"
              f"\\addplot[thick, blue, mark=*] table[x=sprint, y=residue, col sep=comma] {{{f}}};\n"
              f"\\addplot[dashed, gray] table[x=sprint, y=ideale, col sep=comma] {{{f}}};\n"
              f"\\addplot[dotted, thick, orange] table[x=sprint, y=proiezione, col sep=comma] {{{f}}};\n"
              "\\legend{Effettivo, Ideale, Proiezione}\n\\end{axis}\n\\end{tikzpicture}\n"
              f"\\captionof{{figure}}{{Ore residue del progetto al termine dello Sprint {N}}}\n"
              f"\\label{{fig:sprint_{N}_burndown}}\n\\end{{center}}"]

    (uscita / f"sprint_{N}_consuntivo.tex").write_text("\n\n".join(parti) + "\n", encoding="utf-8")

    print(f"Sprint {N}: {len(attivita)} attività, {num(totale_sprint)} ore nello sprint, "
          f"{num(tot_usate)} ore dall'inizio del progetto. File scritti in {uscita}")
    if avvisi:
        print(f"\n{len(avvisi)} avvisi (issue con ore non conteggiate):")
        for x in avvisi:
            print("  - " + x)


if __name__ == "__main__":
    main()
