"""
ore.py -- genera il consuntivo di uno sprint del Piano di Progetto e il
cruscotto del Piano di Qualifica, leggendo ore e pianificazione dal foglio
Google del gruppo e i dati fissi da pianificazione.toml.

Da dove arrivano i dati:
  - Foglio Google, scheda "Registro": ogni riga è un'attività di una persona in
    un ruolo, con i minuti svolti. Appartiene allo sprint in cui cade la sua
    data. Tutte le righe contano nei consuntivi, anche quelle senza issue; le
    righe non valide sono ignorate e segnalate.
  - Foglio Google, scheda "Pianificazione": una riga per issue, con i minuti
    preventivati per ruolo.
  - Foglio Google, scheda "Parametri": date degli sprint.
  - GitHub, per i repository indicati in [repository]: date e sprint delle issue
    (campi indicati in [issue], non quelli del Project) e pull request.
    Inizio e scadenza di un'issue sono, in ordine di priorità:
      1. le date scritte nell'issue;
      2. l'inizio e la fine dello sprint scritto nell'issue;
      3. l'inizio e la fine dello sprint in cui l'issue è stata creata.
    L'issue appartiene allo sprint in cui cade la sua scadenza. I campi sono
    visibili solo ai membri dell'organizzazione, quindi gh deve usare l'account
    di un membro.
Le issue si scrivono #22 (Documentazione) o PoC#22 (PoC), senza distinzione tra
maiuscole e minuscole.

I tempi sono letti, sommati e salvati in minuti, come nel foglio. Diventano ore
solo dove si leggono, cioè nelle tabelle, nei testi e nei grafici dei documenti,
e per calcolare i costi, perché le tariffe sono orarie.

Preventivo e ore svolte si confrontano solo sulle attività che hanno una stima.
Restano fuori dal confronto e dal CPI, ma non dal consuntivo, le ore di verifica
(descrizione che inizia con "Verifica:"), quelle senza issue e quelle la cui
issue non è nella scheda Pianificazione o non ha un preventivo. Le issue
annullate o duplicate su GitHub sono escluse dalla pianificazione.
L'avanzamento del progetto si misura invece sul preventivo della candidatura:
ore per ruolo del gruppo (sezione [ruoli]) e 95 ore per membro ([gruppo]).

Per lo sprint N scrive, nella cartella indicata in [uscita] cartella
(Piano di Progetto):
  sprint_N_consuntivo.tex  ore e costi dello sprint per membro e ruolo,
                           preventivo e consuntivo per ruolo con lo scostamento
                           complessivo del progetto, avanzamento per ruolo e
                           tendenza, ore per membro, Burndown di progetto;
  sprint_N_burndown.csv    dati del Burndown in minuti, convertiti in ore dal
                           grafico (richiede pgfplots nel documento).
e nella cartella indicata in [uscita] cruscotto (Piano di Qualifica):
  cruscotto_processo.tex   metriche di processo dello sprint N con l'esito
                           rispetto alle soglie di [metriche];
  cruscotto_prodotto.tex   metriche di prodotto, con l'indice di Gulpease dei
                           documenti compilati in output/ (serve pdftotext);
  cruscotto_andamento.tex  grafici dell'andamento sprint per sprint delle metriche
                           di processo, con i dati in cruscotto_andamento.csv.
L'RSI confronta i requisiti dell'Analisi dei Requisiti nel ramo di [requisiti]
all'inizio e alla fine dello sprint: aggiornare il ramo con git fetch prima di
lanciare lo script.
Le metriche che i dati non permettono di ricavare risultano N.D.
I file si possono rigenerare quante volte serve: vengono sovrascritti.

Requisiti: Python 3.11+, connessione a Internet (il foglio deve essere visibile
a chi ha il link) e GitHub CLI (`gh`) autenticato. Per il Gulpease serve
pdftotext (Poppler); se manca, la metrica risulta N.D.

Uso, dalla radice del repository:
    python .github/scripts/ore/ore.py 3
    python .github/scripts/ore/ore.py 3 --uscita esempio_ore
"""
import argparse
import csv
import io
import json
import re
import os
import shutil
import subprocess
import sys
import tomllib
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

QUI = Path(__file__).parent
# Percorso del CSV del Burndown visto dal documento che compila (nel Piano di
# Progetto i file generati stanno in chapter/generati/)
PERCORSO_CSV = "chapter/generati"
# Stesso percorso per i file del cruscotto, visti dal Piano di Qualifica
PERCORSO_CSV_QUALIFICA = "chapter/generati"

# ============================ LETTURA DATI ============================

def trova_gh():
    for candidato in (os.environ.get("GH"), shutil.which("gh"),
                      r"C:\Program Files\GitHub CLI\gh.exe"):
        if candidato and Path(candidato).exists():
            return candidato
    sys.exit("GitHub CLI (gh) non trovato: installalo o indica il percorso nella variabile GH.")


def leggi_scheda(foglio, scheda, colonne):
    """Righe non vuote di una scheda del foglio Google, come coppie (numero di riga, valori).
    colonne: chiave usata dallo script -> nome della colonna nella scheda."""
    indirizzo = f"https://docs.google.com/spreadsheets/d/{foglio}/export?format=csv&gid={scheda}"
    try:
        with urllib.request.urlopen(indirizzo, timeout=30) as risposta:
            # Se il foglio non è condiviso, Google risponde con la pagina di accesso (HTML)
            if risposta.headers.get_content_type() != "text/csv":
                sys.exit("Il foglio delle ore non è leggibile: il foglio deve essere visibile "
                         "a chiunque abbia il link.")
            testo = risposta.read().decode("utf-8-sig")
    except OSError as e:
        sys.exit(f"Errore nella lettura del foglio delle ore: {e}")
    lettore = csv.DictReader(io.StringIO(testo, newline=""))
    mancanti = [c for c in colonne.values() if c not in (lettore.fieldnames or [])]
    if mancanti:
        sys.exit(f"Nel foglio delle ore (gid {scheda}) mancano le colonne: {', '.join(mancanti)}.")
    righe = []
    for n, valori in enumerate(lettore, start=2):  # la riga 1 è l'intestazione
        r = {k: (valori[c] or "").strip() for k, c in colonne.items()}
        if any(r.values()):
            righe.append((n, r))
    return righe


def leggi_sprint(conf):
    """Date degli sprint ([calendario]): numero -> (inizio, fine)."""
    cal = conf["calendario"]
    righe = leggi_scheda(conf["registro"]["foglio"], cal["scheda"],
                         {k: cal[k] for k in ("sprint", "inizio", "fine")})
    try:
        return {int(r["sprint"]): (date.fromisoformat(r["inizio"]), date.fromisoformat(r["fine"]))
                for _, r in righe}
    except ValueError as e:
        sys.exit(f"Date degli sprint non valide nel foglio delle ore: {e}")


def sprint_del(giorno, sprint):
    """Numero dello sprint in cui cade un giorno, None se non cade in nessuno."""
    return next((k for k, (inizio, fine) in sprint.items() if inizio <= giorno <= fine), None)


def riferimento(testo, repository):
    """Riferimento a un'issue in forma unica: "Poc#22" -> "PoC#22", "131" -> "#131".
    None se il testo non indica una sola issue di uno dei repository di [repository]."""
    trovato = re.fullmatch(r"([A-Za-z]*)\s*#?\s*([0-9]+)", testo)
    prefissi = {p.rstrip("#").lower(): p for p in repository}
    if not trovato or trovato[1].lower() not in prefissi:
        return None
    return f"{prefissi[trovato[1].lower()]}{int(trovato[2])}"


def leggi_registro(conf, sprint, avvisi):
    """Righe valide del registro delle ore ([registro]), con i minuti svolti, lo sprint ricavato
    dalla data e il riferimento all'issue (None se manca). Le righe non valide sono ignorate e
    segnalate in avvisi."""
    reg = conf["registro"]
    colonne = {k: reg[k] for k in ("data", "persona", "ruolo", "minuti", "descrizione", "issue")}
    righe = []
    for n, r in leggi_scheda(reg["foglio"], reg["scheda"], colonne):
        rif = f"registro, riga {n} ({r['issue'] or 'senza issue'} {r['descrizione']})"
        try:
            giorno = date.fromisoformat(r["data"])
        except ValueError:
            avvisi.append(f"{rif}: data mancante o non valida ('{r['data']}'), ignorata"); continue
        s = sprint_del(giorno, sprint)
        if s is None:
            avvisi.append(f"{rif}: la data {giorno} non cade in nessuno sprint, ignorata")
        elif r["persona"] not in conf["gruppo"]["membri"]:
            avvisi.append(f"{rif}: persona '{r['persona']}' non presente in [gruppo], ignorata")
        elif r["ruolo"] not in conf["ruoli"]:
            avvisi.append(f"{rif}: ruolo '{r['ruolo']}' non presente in [ruoli], ignorata")
        elif not re.fullmatch(r"[0-9]+", r["minuti"]) or int(r["minuti"]) == 0:
            avvisi.append(f"{rif}: minuti mancanti o non validi ('{r['minuti']}'), ignorata")
        else:
            issue = riferimento(r["issue"], conf["repository"])
            if r["issue"] and not issue:
                avvisi.append(f"{rif}: issue non riconosciuta, ore contate solo nel consuntivo")
            righe.append({"riga": n, "sprint": s, "membro": r["persona"],
                          "ruolo": r["ruolo"], "minuti": int(r["minuti"]),
                          "verifica": r["descrizione"].lower().startswith("verifica:"),
                          "issue": issue})
    return righe


def leggi_issue(conf):
    """Issue dei repository di [repository] su GitHub: riferimento -> stato, date di creazione e
    chiusura e valori dei campi ("campi": nome -> valore)."""
    query = """query($owner: String!, $name: String!, $endCursor: String) {
      repository(owner: $owner, name: $name) { issues(first: 100, after: $endCursor) {
        pageInfo { hasNextPage endCursor }
        nodes { number state stateReason createdAt closedAt issueFieldValues(first: 25) { nodes {
          ... on IssueFieldDateValue { value field { ... on IssueFieldDate { name } } }
          ... on IssueFieldSingleSelectValue { value field { ... on IssueFieldSingleSelect { name } } }
        } } } } } }"""
    stato = {}
    for prefisso, repository in conf["repository"].items():
        owner, nome = repository.split("/")
        r = subprocess.run([trova_gh(), "api", "graphql", "--paginate", "-f", f"query={query}",
                            "-f", f"owner={owner}", "-f", f"name={nome}",
                            "--jq", ".data.repository.issues.nodes[]"],
                           capture_output=True, text=True, encoding="utf-8")
        if r.returncode != 0:
            sys.exit(f"Errore nella lettura delle issue di {repository}:\n{r.stderr}")
        for x in map(json.loads, r.stdout.splitlines()):
            x["campi"] = {v["field"]["name"]: v["value"]
                          for v in x.pop("issueFieldValues")["nodes"] if v.get("field")}
            stato[f"{prefisso}{x['number']}"] = x
    # Senza i campi tutte le date verrebbero ricavate dalla creazione, con indici sbagliati
    if not any(x["campi"].get(campo) for x in stato.values() for campo in conf["issue"].values()):
        sys.exit("Nessuna issue ha date o sprint: i campi sono visibili solo ai membri "
                 "dell'organizzazione, controllare l'account con gh auth status.")
    return stato


def date_issue(x, conf, sprint):
    """Inizio e scadenza di un'issue di leggi_issue e True se sono serviti i dati di creazione.
    Le date mancanti sono quelle dello sprint scritto nell'issue o, se manca, dello sprint in cui è
    stata creata. Se così l'inizio supera la scadenza, vale lo sprint della data presente.
    Le date che non si possono ricavare sono None."""
    inizio, scadenza = (date.fromisoformat(v) if (v := x["campi"].get(conf["issue"][k])) else None
                        for k in ("inizio", "scadenza"))
    if inizio and scadenza:
        return inizio, scadenza, False
    numero = re.search(r"[0-9]+", x["campi"].get(conf["issue"]["sprint"]) or "")
    s = int(numero[0]) if numero else None
    da_creazione = s not in sprint
    if da_creazione:
        s = sprint_del(date.fromisoformat(x["createdAt"][:10]), sprint)
    presente = inizio or scadenza
    if presente and (s is None or (inizio and inizio > sprint[s][1])
                     or (scadenza and scadenza < sprint[s][0])):
        s = sprint_del(presente, sprint)
    if s is None:
        return inizio, scadenza, da_creazione
    return inizio or sprint[s][0], scadenza or sprint[s][1], da_creazione


def leggi_pianificazione(conf, sprint, stato, avvisi):
    """Issue della scheda Pianificazione ([pianificazione]): riferimento -> date (lette da GitHub,
    stato), sprint della scadenza e minuti preventivati per ruolo e in totale. Le righe senza issue o
    con un'issue di cui non si ricavano le date sono ignorate e segnalate in avvisi. Sono segnalate
    anche le issue con le date ricavate dalla creazione e quelle senza preventivo (che contano solo
    nel TCR)."""
    pian = conf["pianificazione"]
    colonne = {"issue": pian["issue"]} | {r: r for r in conf["ruoli"]}
    issue = {}
    for n, r in leggi_scheda(conf["registro"]["foglio"], pian["scheda"], colonne):
        dove = f"pianificazione, riga {n} ({r['issue'] or 'senza issue'})"
        rif = riferimento(r["issue"], conf["repository"])
        if rif is None or rif in issue:
            avvisi.append(f"{dove}: issue {'già presente' if rif else 'mancante o non riconosciuta'}, ignorata")
            continue
        if rif not in stato:
            avvisi.append(f"{dove}: issue non trovata su GitHub, ignorata")
            continue
        inizio, scadenza, da_creazione = date_issue(stato[rif], conf, sprint)
        s = sprint_del(scadenza, sprint) if scadenza else None
        if s is None or inizio is None or inizio > scadenza:
            avvisi.append(f"{dove}: " + ("date e sprint mancanti e issue creata fuori dagli sprint"
                                         if scadenza is None or inizio is None
                                         else "la scadenza non cade in nessuno sprint" if s is None
                                         else "l'inizio è dopo la scadenza") + ", ignorata")
            continue
        if da_creazione:
            avvisi.append(f"{dove}: date e sprint da compilare nell'issue, considerata dal {inizio} al "
                          f"{scadenza} in base alla creazione ({stato[rif]['createdAt'][:10]})")
        minuti = {}
        for ruolo in conf["ruoli"]:
            valore = r[ruolo]
            if valore and not re.fullmatch(r"[0-9]+", valore):
                avvisi.append(f"{dove}: minuti di {ruolo} non validi ('{valore}', serve un numero intero), "
                              "contati come 0")
                valore = ""
            minuti[ruolo] = int(valore or 0)
        if not any(minuti.values()):
            avvisi.append(f"{dove}: minuti preventivati mancanti, esclusa da SPI, CPI e confronto con il preventivo")
        issue[rif] = {"sprint": s, "inizio": inizio, "scadenza": scadenza,
                      "minuti": minuti, "prev": sum(minuti.values())}
    return issue


def aggiungi_chiusure(issue, stato, avvisi):
    """Aggiunge alle issue pianificate la data di chiusura su GitHub ("chiusa", None se ancora
    aperte) e toglie dalla pianificazione quelle annullate ("not planned") o duplicate."""
    for rif in list(issue):
        x = stato[rif]
        if x["stateReason"] in ("NOT_PLANNED", "DUPLICATE"):
            avvisi.append(f"pianificazione, {rif}: issue annullata o duplicata su GitHub, ignorata")
            del issue[rif]
            continue
        issue[rif]["chiusa"] = (date.fromisoformat(x["closedAt"][:10])
                                if x["state"] == "CLOSED" else None)


def leggi_pull_request(repository):
    """Pull request unite in main, con le revisioni (per PR Resolution Time e Review Coverage)."""
    r = subprocess.run([trova_gh(), "pr", "list", "--repo", repository, "--state", "merged",
                        "--base", "main", "--limit", "1000",
                        "--json", "number,author,createdAt,mergedAt,reviews"],
                       capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        sys.exit(f"Errore nella lettura delle pull request di {repository}:\n{r.stderr}")
    pr = []
    for p in json.loads(r.stdout):
        autore = (p.get("author") or {}).get("login")
        pr.append({
            "numero": p["number"],
            "aperta": datetime.fromisoformat(p["createdAt"].replace("Z", "+00:00")),
            "unita": datetime.fromisoformat(p["mergedAt"].replace("Z", "+00:00")),
            # Approvata da un membro diverso dall'autore
            "approvata": any(v["state"] == "APPROVED" and (v.get("author") or {}).get("login") != autore
                             for v in p.get("reviews") or []),
        })
    return pr


def requisiti_al(conf_req, giorno):
    """Requisiti (codice -> descrizione) presenti nel ramo indicato alla fine del giorno dato,
    letti dalle tabelle dei file .tex della cartella dei requisiti. {} se il ramo non li aveva."""
    radice = QUI.parents[2]
    rif = subprocess.run(["git", "rev-list", "-1", "--first-parent", f"--before={giorno} 23:59:59",
                          conf_req["ramo"]], cwd=radice, capture_output=True, text=True).stdout.strip()
    if not rif:
        return {}
    cartella = conf_req["cartella"].rstrip("/") + "/"
    file = subprocess.run(["git", "ls-tree", "-r", "--name-only", rif, cartella], cwd=radice,
                          capture_output=True, text=True, encoding="utf-8").stdout.split("\n")
    requisiti = {}
    for nome in (x for x in file if x.endswith(".tex")):
        testo = subprocess.run(["git", "show", f"{rif}:{nome}"], cwd=radice,
                               capture_output=True).stdout.decode("utf-8", "replace")
        for codice, descrizione in re.findall(
                r"\\mbox\{(R\d+-[A-Z]-[A-Za-z]+)\}\s*&[^&]*&\s*([^&]*)&", testo):
            requisiti[codice] = re.sub(r"\s+", " ", descrizione).strip()
    return requisiti


def stabilita_requisiti(conf_req, inizio, fine):
    """RSI: quota dei requisiti di fine sprint che esistevano già, identici, all'inizio dello
    sprint. None se all'inizio non c'erano requisiti nel ramo (nessun termine di confronto)."""
    prima = requisiti_al(conf_req, inizio - timedelta(days=1))
    dopo = requisiti_al(conf_req, fine)
    if not prima or not dopo:
        return None
    return sum(prima.get(c) == d for c, d in dopo.items()) / len(dopo)


def gulpease(pdf):
    """Indice di Gulpease del testo discorsivo di un PDF (servono i paragrafi di almeno
    15 parole: tabelle, indici ed elenchi di codici altererebbero il conteggio delle frasi).
    Restituisce None se il PDF o pdftotext non sono disponibili."""
    programma = shutil.which("pdftotext")
    if not programma or not Path(pdf).exists():
        return None
    testo = subprocess.run([programma, "-enc", "UTF-8", str(pdf), "-"],
                           capture_output=True).stdout.decode("utf-8", "replace")
    parola = r"[A-Za-zÀ-ÿ]+"
    paragrafi = [re.sub(r"\s+", " ", x).strip() for x in re.split(r"\n\s*\n", testo)]
    prosa = " ".join(x for x in paragrafi if len(re.findall(parola, x)) >= 15
                     and re.search(r"[a-zà-ÿ][.!?]( |$)", x) and ". . ." not in x)
    parole = re.findall(parola, prosa)
    if not parole:
        return None
    frasi = len(re.findall(r"[a-zà-ÿ)][.!?;](?= |$)", prosa)) or 1
    return 89 + (300 * frasi - 10 * sum(map(len, parole))) / len(parole)


# ============================ FORMATTAZIONE ============================

def num(x):
    s = f"{x:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def ore(minuti):
    """Minuti mostrati in ore: 90 -> "1,50"."""
    return num(minuti / 60)


def costo(minuti, tariffa):
    """Costo in euro di un tempo in minuti, data la tariffa oraria."""
    return minuti * tariffa / 60


def euro(x):
    # Il simbolo è scritto sempre in Latin Modern (come nel preventivo), qualunque
    # sia il font del documento: con il font T1 predefinito \texteuro ha una forma diversa.
    return num(x) + "~{\\fontfamily{lmr}\\selectfont\\texteuro}"


def perc(x):
    return num(100 * x) + "\\%"


def segno(x, formato=num):
    """Scostamento con il segno esplicito: "+1,50", "$-$1,50", "0,00"."""
    x = round(x, 4)
    return ("+" if x > 0 else "$-$" if x < 0 else "") + formato(abs(x))


def intervalli(numeri):
    """Numeri crescenti in forma compatta: [2, 3, 4, 7] -> "2-4, 7"."""
    gruppi = []
    for n in numeri:
        if gruppi and n == gruppi[-1][1] + 1:
            gruppi[-1][1] = n
        else:
            gruppi.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in gruppi)


def grassetto(x):
    return f"\\textbf{{{x}}}"


def tex(s):
    for a, b in (("\\", "\\textbackslash{}"), ("&", "\\&"), ("%", "\\%"), ("$", "\\$"),
                 ("#", "\\#"), ("_", "\\_"), ("{", "\\{"), ("}", "\\}")):
        s = s.replace(a, b)
    return s


def tabella(colonne, intestazione, righe, didascalia, etichetta, legenda="", stretta=False):
    """Tabella con la didascalia sotto (stile del Piano di Progetto). stretta: meno spazio tra
    le colonne, per le tabelle con molti importi."""
    t = ["\\begin{center}", "\t\\renewcommand{\\arraystretch}{1.3}", "\t\\small",
         *(["\t\\setlength{\\tabcolsep}{3pt}"] if stretta else []),
         f"\t\\begin{{tabular}}{{{colonne}}}", "\t\t\\hline", "\t\t\\rowcolor[gray]{0.88}",
         "\t\t" + " & ".join(grassetto(h) for h in intestazione) + " \\\\", "\t\t\\hline"]
    t += ["\t\t" + " & ".join(r) + " \\\\ \\hline" for r in righe]
    t += ["\t\\end{tabular}"]
    if legenda:
        t += [f"\t\\\\[2pt]{{\\footnotesize {legenda}}}"]
    t += [f"\t\\captionof{{table}}{{{didascalia}}}", f"\t\\label{{{etichetta}}}", "\\end{center}"]
    return "\n".join(t)


def tabella_mobile(colonne, intestazione, righe, didascalia, etichetta):
    """Tabella in ambiente table, con la didascalia sopra (stile del Piano di Qualifica)."""
    t = ["\\begin{table}[htbp]", "\t\\centering", f"\t\\caption{{{didascalia}}}",
         f"\t\\label{{{etichetta}}}", "\t\\small", f"\t\\begin{{tabular}}{{{colonne}}}",
         "\t\t\\hline", "\t\t\\rowcolor[gray]{0.88}",
         "\t\t" + " & ".join(grassetto(h) for h in intestazione) + " \\\\", "\t\t\\hline"]
    t += ["\t\t" + " & ".join(r) + " \\\\ \\hline" for r in righe]
    t += ["\t\\end{tabular}", "\\end{table}"]
    return "\n".join(t)


def esito(valore, soglie):
    """O (ottimale), A (accettabile) o N (non accettabile) rispetto alle soglie
    di [metriche]: con verso "alto" sono migliori i valori alti, con "basso" quelli bassi."""
    if valore is None:
        return "N.D."
    meglio = (lambda x, s: x >= s) if soglie["verso"] == "alto" else (lambda x, s: x <= s)
    if meglio(round(valore, 4), soglie["ottimale"]):
        return "O"
    return "A" if meglio(round(valore, 4), soglie["accettabile"]) else "N"


# ============================== PROGRAMMA ==============================

def main():
    arg = argparse.ArgumentParser(description="Genera il consuntivo di uno sprint.")
    arg.add_argument("sprint", type=int, help="numero dello sprint")
    arg.add_argument("--uscita", help="cartella di uscita (predefinita: [uscita] di pianificazione.toml)")
    a = arg.parse_args()
    N = a.sprint
    sys.stdout.reconfigure(encoding="utf-8")

    conf = tomllib.loads((QUI / "pianificazione.toml").read_text(encoding="utf-8"))
    # Ruoli: nome, sigla, tariffa oraria e minuti totali del Preventivo (in ore nella configurazione)
    RUOLI = [(nome, r["sigla"], r["tariffa"], r["ore_totali"] * 60) for nome, r in conf["ruoli"].items()]
    SIGLA = {r: s for r, s, _, _ in RUOLI}
    TARIFFA = {r: t for r, _, t, _ in RUOLI}
    MEMBRI = conf["gruppo"]["membri"]
    ORE_MEMBRO = conf["gruppo"]["ore_per_membro"]
    LEGENDA = ", ".join(f"{s} = {r}" for r, s, _, _ in RUOLI)
    uscita = Path(a.uscita or conf["uscita"]["cartella"])
    uscita.mkdir(parents=True, exist_ok=True)

    SPRINT = leggi_sprint(conf)
    if N not in SPRINT:
        sys.exit(f"Lo Sprint {N} non esiste nel foglio delle ore (sprint trovati: {sorted(SPRINT)}).")
    ULTIMO = max(SPRINT)
    INIZIO_PROGETTO, FINE_PROGETTO = SPRINT[min(SPRINT)][0], SPRINT[ULTIMO][1]

    # --- Tempo svolto secondo il registro: (sprint, membro, ruolo) -> minuti
    avvisi = []
    minuti = defaultdict(int)
    REGISTRO = leggi_registro(conf, SPRINT, avvisi)
    for r in REGISTRO:
        minuti[(r["sprint"], r["membro"], r["ruolo"])] += r["minuti"]
    attivita = [r for r in REGISTRO if r["sprint"] == N]

    # --- Issue pianificate e righe del registro confrontabili con il loro preventivo
    STATO = leggi_issue(conf)
    ISSUE = leggi_pianificazione(conf, SPRINT, STATO, avvisi)
    aggiungi_chiusure(ISSUE, STATO, avvisi)
    STIMATE = {rif: i for rif, i in ISSUE.items() if i["prev"]}
    CONFRONTABILI = [r for r in REGISTRO if r["issue"] in STIMATE and not r["verifica"]]
    senza_stima = [r for r in REGISTRO if r["sprint"] <= N and r["issue"] not in STIMATE
                   and not r["verifica"]]
    if senza_stima:
        avvisi.append(f"registro, {ore(sum(r['minuti'] for r in senza_stima))} ore senza issue o con issue senza "
                      "preventivo, escluse dal CPI e dal confronto con il preventivo: righe "
                      f"{intervalli([r['riga'] for r in senza_stima])}")

    def cumulate(fino_a, m=None, r=None):
        return sum(x for (s, mm, rr), x in minuti.items()
                   if s <= fino_a and (m is None or mm == m) and (r is None or rr == r))

    parti = ["% FILE GENERATO DA .github/scripts/ore/ore.py: non modificare a mano."]

    totale_sprint = sum(r["minuti"] for r in attivita)

    # 1. Ore e costi dello sprint per membro e ruolo
    righe, tot_ruolo = [], defaultdict(int)
    for m in MEMBRI:
        riga, tot, speso = [m], 0, 0
        for r, *_ in RUOLI:
            x = minuti[(N, m, r)]
            riga.append(ore(x) if x else "--"); tot += x; speso += costo(x, TARIFFA[r]); tot_ruolo[r] += x
        righe.append(riga + [grassetto(ore(tot)), euro(speso)])
    righe.append([grassetto("Ore")] + [grassetto(ore(tot_ruolo[r])) for r, *_ in RUOLI]
                 + [grassetto(ore(sum(tot_ruolo.values()))), ""])
    righe.append([grassetto("Costo")] + [euro(costo(tot_ruolo[r], TARIFFA[r])) for r, *_ in RUOLI]
                 + ["", grassetto(euro(sum(costo(tot_ruolo[r], TARIFFA[r]) for r in tot_ruolo)))])
    parti += ["\\subparagraph{Ore dello sprint}",
              tabella("|l|r|r|r|r|r|r|r|r|", ["Membro"] + [s for _, s, _, _ in RUOLI] + ["Totale", "Costo"],
                      righe, f"Ore e costi per membro e ruolo nello Sprint {N}", f"tab:sprint_{N}_ore",
                      LEGENDA, stretta=True)]

    # 2. Preventivo e consuntivo per ruolo, con il totale dall'inizio del progetto. Il preventivo
    # è la somma dei minuti stimati per le issue: quello di un'issue a cavallo di più sprint è
    # ripartito in proporzione ai giorni di calendario tra inizio previsto e scadenza.
    def quota(i, giorno):
        """Parte dei giorni previsti per l'issue i trascorsa alla fine del giorno dato (0-1)."""
        durata = (i["scadenza"] - i["inizio"]).days + 1
        return min(max((giorno - i["inizio"]).days + 1, 0), durata) / durata

    def previste(r, fino_a):
        return (sum(i["minuti"][r] * quota(i, SPRINT[fino_a][1]) for i in STIMATE.values())
                if fino_a in SPRINT else 0)

    def svolte(r, fino_a):
        return sum(x["minuti"] for x in CONFRONTABILI if x["ruolo"] == r and x["sprint"] <= fino_a)

    def confronto(valori_ruolo, riga):
        """Righe di una tabella di confronto: valori_ruolo dà i minuti (previsti, svolti) di un
        ruolo, riga ne ricava le celle a partire da minuti e costi."""
        righe, tot = [], [0, 0, 0, 0]
        for r, _, t, _ in RUOLI:
            p, e = valori_ruolo(r)
            valori = (p, e, costo(p, t), costo(e, t))
            righe.append([r] + riga(*valori))
            tot = [a + b for a, b in zip(tot, valori)]
        return righe + [[grassetto("Totale")] + [grassetto(c) for c in riga(*tot)]]

    escluse = totale_sprint - sum(r["minuti"] for r in CONFRONTABILI if r["sprint"] == N)
    prev, eff = (sum(f(r, N) for r, *_ in RUOLI) for f in (previste, svolte))
    scost_costo = sum(costo(svolte(r, N) - previste(r, N), t) for r, _, t, _ in RUOLI)
    parti += [
        "\\subparagraph{Preventivo e consuntivo per ruolo}",
        f"La Tabella~\\ref{{tab:sprint_{N}_confronto}} confronta le ore stimate per le \\textit{{issue}} pianificate "
        "con quelle svolte sulle stesse \\textit{issue}. Le stime delle \\textit{issue} che ricadono in più sprint "
        "sono ripartite in proporzione ai giorni. Uno scostamento positivo indica che sono state svolte più ore "
        "del previsto; uno negativo può indicare un risparmio oppure attività non ancora concluse."
        + (f" Il confronto non comprende {ore(escluse)} ore dello sprint per cui non è prevista una stima, "
           "come quelle di verifica." if escluse else ""),
        tabella("|l|r|r|r|r|r|r|", ["Ruolo", "Ore prev.", "Ore svolte", "Scost. ore", "Costo prev.",
                                    "Costo eff.", "Scost. costo"],
                confronto(lambda r: (previste(r, N) - previste(r, N - 1), svolte(r, N) - svolte(r, N - 1)),
                          lambda p, e, cp, ce: [ore(p), ore(e), segno(e - p, ore), euro(cp), euro(ce),
                                                segno(ce - cp, euro)]),
                f"Preventivo e consuntivo per ruolo nello Sprint {N}", f"tab:sprint_{N}_confronto", stretta=True),
        f"Dall'inizio del progetto lo scostamento complessivo è di {segno(eff - prev, ore)} ore"
        + (f" ({segno((eff - prev) / prev, perc)})" if prev else "") + f", pari a {segno(scost_costo, euro)}."]

    # 3. Avanzamento rispetto al preventivo della candidatura, per ruolo
    righe = []
    for r, s, t, o in RUOLI:
        usate = cumulate(N, r=r)
        righe.append([r, ore(o), ore(usate), ore(o - usate), perc(usate / o), euro(costo(o - usate, t))])
    tot_prev = sum(o for *_, o in RUOLI)
    tot_usate = cumulate(N)
    costo_residuo = sum(costo(o - cumulate(N, r=r), t) for r, _, t, o in RUOLI)
    righe.append([grassetto("Totale"), grassetto(ore(tot_prev)), grassetto(ore(tot_usate)),
                  grassetto(ore(tot_prev - tot_usate)), grassetto(perc(tot_usate / tot_prev)),
                  grassetto(euro(costo_residuo))])
    parti += ["\\subparagraph{Avanzamento rispetto al preventivo}",
              tabella("|l|r|r|r|r|r|", ["Ruolo", "Ore prev.", "Ore consumate", "Ore residue",
                                        "\\% consumata", "Costo residuo"], righe,
                      f"Avanzamento per ruolo al termine dello Sprint {N}", f"tab:sprint_{N}_avanzamento",
                      stretta=True)]

    # Tendenza: durata trascorsa contro tempo consumato, proiezione lineare
    giorni_tot = (FINE_PROGETTO - INIZIO_PROGETTO).days + 1
    quota_tempo = ((SPRINT[N][1] - INIZIO_PROGETTO).days + 1) / giorni_tot
    proiezione = tot_usate / quota_tempo
    parti += [
        f"Al termine dello Sprint {N} è trascorso il {perc(quota_tempo)} della durata del progetto "
        f"e sono state consumate {ore(tot_usate)} ore, pari al {perc(tot_usate / tot_prev)} del preventivo. "
        f"Mantenendo il ritmo attuale, al termine del progetto il gruppo avrebbe svolto circa "
        f"{ore(proiezione)} ore sulle {ore(tot_prev)} preventivate"
        + (", con un ritardo da recuperare negli sprint successivi." if proiezione < tot_prev
           else ", con il rischio di superare il preventivo.")]

    # 4. Ore svolte da ciascun membro dall'inizio del progetto e residuo sulle 95
    righe, col = [], defaultdict(int)
    for m in MEMBRI:
        riga, tot = [m], 0
        for r, *_ in RUOLI:
            x = cumulate(N, m, r)
            riga.append(ore(x) if x else "--"); tot += x; col[r] += x
        riga += [grassetto(ore(tot)), ore(ORE_MEMBRO * 60 - tot)]; righe.append(riga)
    righe.append([grassetto("Totale")] + [grassetto(ore(col[r])) for r, *_ in RUOLI]
                 + [grassetto(ore(tot_usate)), grassetto(ore(ORE_MEMBRO * 60 * len(MEMBRI) - tot_usate))])
    parti += ["\\subparagraph{Ore per membro}",
              tabella("|l|r|r|r|r|r|r|r|r|", ["Membro"] + [s for _, s, _, _ in RUOLI] + ["Svolte", "Residue"],
                      righe, f"Ore svolte per membro e ruolo dall'inizio del progetto e ore residue "
                      f"sulle {ORE_MEMBRO} individuali, al termine dello Sprint {N}",
                      f"tab:sprint_{N}_ore_membro", LEGENDA)]

    # 5. Burndown di progetto: dati salvati in minuti, il grafico li divide per 60 per mostrare le ore
    csv = ["sprint,residue,ideale,proiezione"]
    media = tot_usate / N
    for s in range(0, ULTIMO + 1):
        g = 0 if s == 0 else (SPRINT[s][1] - INIZIO_PROGETTO).days + 1
        ideale = tot_prev * (1 - g / giorni_tot)
        residue = f"{tot_prev - cumulate(s)}" if s <= N else "nan"
        proj = f"{max(tot_prev - media * s, 0):.0f}" if s >= N else "nan"
        csv.append(f"{s},{residue},{ideale:.0f},{proj}")
    (uscita / f"sprint_{N}_burndown.csv").write_text("\n".join(csv) + "\n", encoding="utf-8")
    f = f"{PERCORSO_CSV}/sprint_{N}_burndown.csv"
    parti += ["\\subparagraph{Burndown}",
              "\\begin{center}\n\\begin{tikzpicture}\n"
              "\\begin{axis}[width=0.9\\textwidth, height=6.5cm, xlabel={Sprint}, ylabel={Ore residue},"
              f" xmin=0, xmax={ULTIMO}, ymin=0, xtick={{0,...,{ULTIMO}}}, grid=major, legend pos=north east,"
              " unbounded coords=jump]\n"
              f"\\addplot[thick, blue, mark=*] table[x=sprint, y expr=\\thisrow{{residue}}/60, col sep=comma] {{{f}}};\n"
              f"\\addplot[dashed, gray] table[x=sprint, y expr=\\thisrow{{ideale}}/60, col sep=comma] {{{f}}};\n"
              f"\\addplot[dotted, thick, orange] table[x=sprint, y expr=\\thisrow{{proiezione}}/60, col sep=comma] {{{f}}};\n"
              "\\legend{Effettivo, Ideale, Proiezione}\n\\end{axis}\n\\end{tikzpicture}\n"
              f"\\captionof{{figure}}{{Ore residue del progetto al termine dello Sprint {N}}}\n"
              f"\\label{{fig:sprint_{N}_burndown}}\n\\end{{center}}"]

    (uscita / f"sprint_{N}_consuntivo.tex").write_text("\n\n".join(parti) + "\n", encoding="utf-8")

    print(f"Sprint {N}: {len(attivita)} attività, {ore(totale_sprint)} ore nello sprint, "
          f"{ore(tot_usate)} ore dall'inizio del progetto. File scritti in {uscita}")

    # ===================== CRUSCOTTO DEL PIANO DI QUALIFICA =====================
    # Metriche di processo e di prodotto al termine dello sprint N, con l'esito
    # rispetto alle soglie di [metriche] (le stesse del Piano di Qualifica), e
    # andamento sprint per sprint delle metriche di processo.
    # Ogni metrica di [metriche] ha un "id" che dice allo script come calcolarla:
    # i codici (MPC-n, MPD-n) si possono rinumerare senza toccare il codice.
    METRICHE = conf["metriche"]
    CODICE = {m["id"]: c for c, m in METRICHE.items()}
    uscita_q = Path(a.uscita or conf["uscita"]["cruscotto"])
    uscita_q.mkdir(parents=True, exist_ok=True)

    PR = [p for repository in conf["repository"].values() for p in leggi_pull_request(repository)]

    def chiusa_entro(i, giorno):
        return i["chiusa"] is not None and i["chiusa"] <= giorno

    def misura(s):
        """Valori delle metriche di processo al termine dello sprint s (id -> valore o None)."""
        inizio, fine = SPRINT[s]
        v = {}
        # SPI e CPI, cumulati dall'inizio del progetto sulle issue con scadenza entro lo sprint s:
        # PV = minuti preventivati, EV = minuti preventivati di quelle chiuse entro la fine dello
        # sprint s, AC = minuti svolti su quelle issue fino allo sprint s, esclusa la verifica.
        in_scadenza = {rif: i for rif, i in STIMATE.items() if i["sprint"] <= s}
        pv = sum(i["prev"] for i in in_scadenza.values())
        ev = sum(i["prev"] for i in in_scadenza.values() if chiusa_entro(i, fine))
        ac = sum(r["minuti"] for r in CONFRONTABILI if r["sprint"] <= s and r["issue"] in in_scadenza)
        v["spi"] = ev / pv if pv else None
        v["cpi"] = ev / ac if ac else None
        # RSI: requisiti dell'Analisi dei Requisiti invariati nello sprint s
        v["rsi"] = stabilita_requisiti(conf["requisiti"], inizio, fine)
        # TCR: issue dello sprint s chiuse entro la loro scadenza (non cumulativo)
        dello_sprint = [i for i in ISSUE.values() if i["sprint"] == s]
        v["tcr"] = (sum(chiusa_entro(i, i["scadenza"]) for i in dello_sprint) / len(dello_sprint)
                    if dello_sprint else None)
        # PRRT e RC: pull request unite in main durante lo sprint s
        pr = [p for p in PR if inizio <= p["unita"].date() <= fine]
        v["prrt"] = (sum((p["unita"] - p["aperta"]).total_seconds() for p in pr) / 86400 / len(pr)
                     if pr else None)
        v["rc"] = sum(p["approvata"] for p in pr) / len(pr) if pr else None
        v["qmcr"] = conformita(v)
        return v

    def conformita(v):
        """QMCR: metriche di processo misurate (escluso il QMCR stesso) che rispettano la soglia
        accettabile. Quelle di prodotto non contano: il Gulpease è noto solo per l'ultimo sprint."""
        misurate = [k for k, x in v.items() if x is not None and CODICE.get(k, "").startswith("MPC")]
        return (sum(esito(v[k], METRICHE[CODICE[k]]) in ("O", "A") for k in misurate) / len(misurate)
                if misurate else None)

    storia = {s: misura(s) for s in range(1, N + 1)}
    valori = dict(storia[N])

    # Indice di Gulpease medio dei documenti compilati in output/ (solo per lo sprint N:
    # i PDF sono quelli attuali, non quelli di fine sprint)
    indici = {doc: gulpease(pdf) for doc, pdf in conf["gulpease"].items()}
    misurati = {d: g for d, g in indici.items() if g is not None}
    valori["gulpease"] = sum(misurati.values()) / len(misurati) if misurati else None
    for d in indici:
        if indici[d] is None:
            avvisi.append(f"Gulpease non calcolato per {d} (manca il PDF o pdftotext)")
    # Requisiti soddisfatti e altre metriche non ricavabili dai dati: N.D.
    for m in METRICHE.values():
        valori.setdefault(m["id"], None)

    def formatta(m, x):
        if x is None:
            return "N.D."
        unita = m.get("unita", "")
        if unita == "%":
            return f"{100 * x:.0f}\\%"
        if unita == "giorni":
            return num(x) + " giorni"
        return num(x)

    def tabella_metriche(prefisso, didascalia, etichetta):
        righe = [[c, m["nome"], formatta(m, valori[m["id"]]), esito(valori[m["id"]], m)]
                 for c, m in METRICHE.items() if c.startswith(prefisso)]
        return tabella_mobile("|c|p{5.5cm}|c|c|", ["Codice", "Metrica", "Valore rilevato", "Esito"],
                              righe, didascalia, etichetta)

    intestazione = "% FILE GENERATO DA .github/scripts/ore/ore.py: non modificare a mano."
    (uscita_q / "cruscotto_processo.tex").write_text("\n\n".join([
        intestazione,
        tabella_metriche("MPC", f"Riepilogo delle metriche di qualità di processo (Sprint {N})",
                         "tab:cruscotto-processo")]) + "\n", encoding="utf-8")
    dettaglio = ", ".join(f"\\textit{{{tex(d)}}} {g:.1f}".replace(".", ",") for d, g in
                          sorted(misurati.items(), key=lambda x: -x[1]))
    (uscita_q / "cruscotto_prodotto.tex").write_text("\n\n".join([
        intestazione,
        tabella_metriche("MPD", f"Riepilogo delle metriche di qualità di prodotto (Sprint {N})",
                         "tab:cruscotto-prodotto")]
        + ([f"Indice di Gulpease dei singoli documenti: {dettaglio}."] if dettaglio else [])) + "\n",
        encoding="utf-8")

    # Andamento sprint per sprint delle metriche con "storico = true" in [metriche]
    storiche = [(c, m) for c, m in METRICHE.items() if m.get("storico")]
    csv = ["sprint," + ",".join(m["id"] for _, m in storiche)]
    for s in range(1, N + 1):
        riga = []
        for _, m in storiche:
            x = storia[s].get(m["id"])
            riga.append("nan" if x is None else f"{100 * x:.1f}" if m.get("unita") == "%" else f"{x:.2f}")
        csv.append(f"{s}," + ",".join(riga))
    (uscita_q / "cruscotto_andamento.csv").write_text("\n".join(csv) + "\n", encoding="utf-8")

    f = f"{PERCORSO_CSV_QUALIFICA}/cruscotto_andamento.csv"
    asse = (f"xmin=1, xmax={max(N, 2)}, xtick={{1,...,{max(N, 2)}}}, xlabel={{Sprint}}, grid=major, "
            "unbounded coords=jump, width=0.75\\textwidth, height=6cm")
    colori = ["blue", "red", "teal", "orange", "violet"]

    def grafico(elenco, opzioni, didascalia, etichetta, soglie=()):
        righe = ["\\begin{figure}[htbp]", "\t\\centering", "\t\\begin{tikzpicture}",
                 f"\t\\begin{{axis}}[{asse}, {opzioni}, legend pos=outer north east, legend cell align=left]"]
        for k, (c, m) in enumerate(elenco):
            righe.append(f"\t\\addplot[thick, mark=*, {colori[k % len(colori)]}] table[x=sprint, "
                         f"y={m['id']}, col sep=comma] {{{f}}};")
            righe.append(f"\t\\addlegendentry{{{c} {m['nome'].split('(')[-1].rstrip(')')}}}")
        for valore, nome in soglie:
            righe.append(f"\t\\addplot[dashed, gray, domain=1:{max(N, 2)}] {{{valore}}};")
            righe.append(f"\t\\addlegendentry{{{nome}}}")
        righe += ["\t\\end{axis}", "\t\\end{tikzpicture}", f"\t\\caption{{{didascalia}}}",
                  f"\t\\label{{{etichetta}}}", "\\end{figure}"]
        return "\n".join(righe)

    # Le metriche senza alcun valore negli sprint considerati non vengono disegnate:
    # una serie vuota sfaserebbe colori e legenda del grafico.
    con_dati = [(c, m) for c, m in storiche
                if any(storia[s].get(m["id"]) is not None for s in storia)]
    indici_ev = [(c, m) for c, m in con_dati if not m.get("unita")]
    percentuali = [(c, m) for c, m in con_dati if m.get("unita") == "%"]
    giorni = [(c, m) for c, m in con_dati if m.get("unita") == "giorni"]
    parti_a = [intestazione]
    if indici_ev:
        parti_a.append(grafico(indici_ev, "ymin=0, ylabel={Valore}, yticklabel style={/pgf/number format/.cd, "
                               "use comma, fixed}",
                               f"Andamento delle metriche di processo cumulative (Sprint 1--{N})",
                               "fig:cruscotto-cumulative",
                               [(x, "Soglia accettabile") for x in sorted({m["accettabile"] for _, m in indici_ev})]))
    if percentuali:
        parti_a.append(grafico(percentuali, "ymin=0, ymax=105, ylabel={Valore (\\%)}",
                               f"Andamento delle metriche di processo non cumulative (Sprint 1--{N})",
                               "fig:cruscotto-andamento"))
    for c, m in giorni:
        parti_a.append(grafico([(c, m)], "ymin=0, ylabel={Giorni}",
                               f"Andamento del {m['nome']} (Sprint 1--{N})",
                               f"fig:cruscotto-{m['id']}",
                               [(m["accettabile"], "Soglia accettabile"), (m["ottimale"], "Soglia ottimale")]))
    (uscita_q / "cruscotto_andamento.tex").write_text("\n\n".join(parti_a) + "\n", encoding="utf-8")

    print(f"Cruscotto dello Sprint {N}: " + ", ".join(
        f"{c} {formatta(m, valori[m['id']])}" for c, m in METRICHE.items() if valori[m["id"]] is not None)
        + f". File scritti in {uscita_q}")
    if avvisi:
        print(f"\n{len(avvisi)} avvisi (dati mancanti o non conteggiati):")
        for x in avvisi:
            print("  - " + x)


if __name__ == "__main__":
    main()
