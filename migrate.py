import sqlite3

c = sqlite3.connect("data/visiteurs.db")
colonnes = [r[1] for r in c.execute("PRAGMA table_info(visitor)")]

if not colonnes:
    print("Table 'visitor' absente : lancez d'abord python run.py une fois, puis relancez ce script.")
else:
    if "cin" not in colonnes:
        c.execute("ALTER TABLE visitor ADD COLUMN cin VARCHAR(30)")
        c.execute("CREATE INDEX ix_visitor_cin ON visitor (cin)")
        print("Colonne 'cin' ajoutée.")
    if "type_piece" not in colonnes:
        c.execute("ALTER TABLE visitor ADD COLUMN type_piece VARCHAR(30)")
        print("Colonne 'type_piece' ajoutée.")
    c.commit()
    print("Base à jour.")
c.close()