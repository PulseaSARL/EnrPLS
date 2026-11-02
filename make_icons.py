from PIL import Image, ImageDraw


def icone(taille, chemin):
    img = Image.new("RGB", (taille, taille), "#0f4c81")
    d = ImageDraw.Draw(img)
    s = taille
    bouclier = [(.5*s, .20*s), (.76*s, .30*s), (.76*s, .52*s),
                (.5*s, .80*s), (.24*s, .52*s), (.24*s, .30*s)]
    d.polygon(bouclier, fill="white")
    d.line([(.38*s, .50*s), (.47*s, .59*s), (.63*s, .40*s)],
           fill="#0f4c81", width=int(.05*s), joint="curve")
    img.save(chemin)


icone(192, "app/static/icon-192.png")
icone(512, "app/static/icon-512.png")
print("Icônes créées.")