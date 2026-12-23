import subprocess #tafsiran: keur ngajalankeun file bot sejen
import sys #tafsiran: nyokot python nu keur dipake di Render

bots = ["inspect_bot.py", "word.py"] #tafsiran: dua bot nu dijalankeun

proses = [] #tafsiran: tempat nyimpen bot nu jalan

for bot in bots: #tafsiran: muter hiji-hiji
    p = subprocess.Popen([sys.executable, bot]) #tafsiran: ngajalankeun botna
    proses.append(p) #tafsiran: diasupkeun ka daftar
    print(f"Jalan: {bot}", flush=True) #tafsiran: beja di log Render

for p in proses:
    p.wait() #tafsiran: nungguan, run.py ulah paeh
