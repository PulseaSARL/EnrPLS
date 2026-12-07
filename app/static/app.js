document.addEventListener("DOMContentLoaded", function () {
  // Aperçu de la photo du CIN
  document.querySelectorAll(".photo-slot input[type=file]").forEach(function (inp) {
    inp.addEventListener("change", function () {
      var slot = inp.closest(".photo-slot");
      var img = slot.querySelector("img");
      if (inp.files && inp.files[0]) {
        img.src = URL.createObjectURL(inp.files[0]);
        slot.classList.add("has-img");
      } else {
        img.removeAttribute("src");
        slot.classList.remove("has-img");
      }
    });
  });

  // ---- Visionneuse de photo (bouton ×, touche Échap ou clic à côté pour fermer) ----
  (function () {
    var st = document.createElement("style");
    st.textContent =
      ".lightbox{position:fixed;inset:0;z-index:1000;background:rgba(8,20,40,.88);display:flex;align-items:center;justify-content:center;padding:3.5rem 1rem 1rem}" +
      ".lightbox img{max-width:100%;max-height:100%;border-radius:12px;background:#fff;box-shadow:0 8px 40px rgba(0,0,0,.5)}" +
      ".lightbox-close,.photo-clear{position:absolute;width:2.6rem;height:2.6rem;border:0;border-radius:50%;background:#fff;color:#14385f;font-size:1.7rem;line-height:1;cursor:pointer;display:flex;align-items:center;justify-content:center;box-shadow:0 2px 10px rgba(0,0,0,.35);padding:0}" +
      ".lightbox-close{top:.8rem;right:.8rem}" +
      ".photo-clear{top:.5rem;right:.5rem;z-index:3;display:none}" +
      ".photo-slot.has-img .photo-clear{display:flex}";
    document.head.appendChild(st);

    var ouverte = null;
    function fermer() {
      if (!ouverte) return;
      document.body.style.overflow = ouverte.avant;
      ouverte.el.remove();
      document.removeEventListener("keydown", surTouche);
      ouverte = null;
    }
    function surTouche(e) { if (e.key === "Escape") fermer(); }
    function ouvrir(src, alt) {
      fermer();
      var box = document.createElement("div");
      box.className = "lightbox";
      box.setAttribute("role", "dialog");
      box.setAttribute("aria-label", "Photo de la pièce d'identité");
      var img = document.createElement("img");
      img.src = src;
      img.alt = alt || "Photo de la pièce d'identité";
      var x = document.createElement("button");
      x.type = "button";
      x.className = "lightbox-close";
      x.setAttribute("aria-label", "Fermer");
      x.textContent = "\u00d7";
      x.addEventListener("click", fermer);
      box.addEventListener("click", function (e) { if (e.target !== img) fermer(); });
      box.appendChild(img);
      box.appendChild(x);
      document.body.appendChild(box);
      ouverte = { el: box, avant: document.body.style.overflow };
      document.body.style.overflow = "hidden";
      document.addEventListener("keydown", surTouche);
      x.focus();
    }

    document.addEventListener("click", function (e) {
      var a = e.target.closest("#known-photo");
      if (a && a.getAttribute("href")) { e.preventDefault(); ouvrir(a.getAttribute("href")); return; }
      var im = e.target.closest("img.cin");
      if (im) { e.preventDefault(); ouvrir(im.currentSrc || im.src, im.alt); }
    });

    // Bouton × sur l'aperçu de la photo qu'on vient de prendre : retire la photo
    document.querySelectorAll(".photo-slot").forEach(function (slot) {
      var inp = slot.querySelector("input[type=file]");
      if (!inp) return;
      var b = document.createElement("button");
      b.type = "button";
      b.className = "photo-clear";
      b.setAttribute("aria-label", "Retirer la photo");
      b.textContent = "\u00d7";
      b.addEventListener("click", function (e) {
        e.preventDefault();
        e.stopPropagation();
        inp.value = "";
        inp.dispatchEvent(new Event("change", { bubbles: true }));
      });
      slot.appendChild(b);
    });
  })();

  // Anti double-clic
  document.querySelectorAll("form[data-once]").forEach(function (f) {
    f.addEventListener("submit", function () {
      var b = f.querySelector("button[type=submit]");
      if (b) {
        setTimeout(function () {
          b.disabled = true;
          b.textContent = "Patientez…";
        }, 0);
      }
    });
  });

  initRecherche();
});

function initRecherche() {
  var nom = document.getElementById("nom");
  if (!nom) return;

  var list = document.getElementById("suggestions");
  var vid = document.getElementById("visitor_id");
  var known = document.getElementById("known");
  var knownText = document.getElementById("known-text");
  var knownPhoto = document.getElementById("known-photo");
  var knownReset = document.getElementById("known-reset");
  var newBlock = document.getElementById("new-block");
  var photoInput = newBlock.querySelector("input[type=file]");
  var homBox = document.getElementById("homonyme-box");
  var cinInput = document.getElementById("cin");
  var typeSel = document.getElementById("type_piece");
  var ocrStatus = document.getElementById("ocr-status");
  var csrfEl = document.querySelector("input[name=csrf_token]");
  var csrf = csrfEl ? csrfEl.value : "";
  var submitBtn = nom.form.querySelector("button[type=submit]");
  var timer = null, current = [], active = -1, seq = 0, ocrSeq = 0;

  function norm(s) {
    return s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/\s+/g, " ").trim();
  }

  function hideList() {
    list.hidden = true;
    list.innerHTML = "";
    current = [];
    active = -1;
    nom.setAttribute("aria-expanded", "false");
  }

  function highlight() {
    Array.prototype.forEach.call(list.children, function (li, i) {
      li.classList.toggle("on", i === active);
    });
  }

  function choose(it, parCin) {
    vid.value = it.id;
    nom.value = it.nom;
    hideList();
    var txt = it.nom + " — déjà venu(e) " + it.visites + " fois";
    if (it.derniere) txt += " (dernière visite le " + it.derniere + ")";
    knownText.textContent = txt + (parCin ? ". Reconnu(e) grâce au numéro de CIN." : ". Aucune photo à refaire.");
    knownPhoto.href = "/photo/" + it.id;
    known.hidden = false;
    newBlock.hidden = true;
    photoInput.disabled = true;
    photoInput.required = false;
  }

  function clearSelection() {
    vid.value = "";
    known.hidden = true;
    newBlock.hidden = false;
    photoInput.disabled = false;
    photoInput.required = true;
  }

  function render(items) {
    list.innerHTML = "";
    current = items;
    active = -1;
    var exact = items.some(function (it) { return norm(it.nom) === norm(nom.value); });
    if (!vid.value) homBox.hidden = !(exact || homBox.dataset.force);
    if (!items.length) { hideList(); return; }
    items.forEach(function (it) {
      var li = document.createElement("li");
      li.setAttribute("role", "option");
      var strong = document.createElement("strong");
      strong.textContent = it.nom;
      var small = document.createElement("small");
      small.textContent = it.visites + " visite" + (it.visites > 1 ? "s" : "") +
        (it.derniere ? " · dernière le " + it.derniere : "") +
        (it.present ? " · déjà présent(e)" : "");
      li.appendChild(strong);
      li.appendChild(small);
      li.addEventListener("pointerdown", function (e) { e.preventDefault(); choose(it, false); });
      list.appendChild(li);
    });
    list.hidden = false;
    nom.setAttribute("aria-expanded", "true");
  }

  nom.addEventListener("input", function () {
    if (vid.value) clearSelection();
    clearTimeout(timer);
    var q = nom.value.trim();
    if (q.length < 2) { hideList(); if (!homBox.dataset.force) homBox.hidden = true; return; }
    timer = setTimeout(function () {
      var mine = ++seq;
      fetch("/api/visiteurs?q=" + encodeURIComponent(q), {
        credentials: "same-origin",
        headers: { Accept: "application/json" }
      })
        .then(function (r) { return r.json(); })
        .then(function (items) { if (mine === seq) render(items); })
        .catch(function () { hideList(); });
    }, 200);
  });

  nom.addEventListener("keydown", function (e) {
    if (list.hidden) return;
    if (e.key === "ArrowDown") { e.preventDefault(); active = Math.min(active + 1, current.length - 1); highlight(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); active = Math.max(active - 1, 0); highlight(); }
    else if (e.key === "Enter" && active >= 0) { e.preventDefault(); choose(current[active], false); }
    else if (e.key === "Escape") { hideList(); }
  });

  nom.addEventListener("blur", function () { setTimeout(hideList, 150); });
  knownReset.addEventListener("click", function () { clearSelection(); nom.focus(); });

  // ---------- Lecture automatique du CIN (OCR) ----------
  function setStatus(type, text, brut) {
    ocrStatus.hidden = false;
    ocrStatus.className = "ocr-status " + type;
    ocrStatus.textContent = text;
    if (brut) {
      var pre = document.createElement("pre");
      pre.textContent = brut;
      ocrStatus.appendChild(pre);
    }
  }

  // Le bouton n'est jamais bloqué : la lecture est une aide, la saisie manuelle reste toujours possible.
  function occupe() {}

  nom.form.addEventListener("submit", function (e) {
    if (!vid.value && !nom.value.trim()) {
      e.preventDefault();
      setStatus("warn", "Saisissez le nom du visiteur : la lecture automatique ne l'a pas trouvé. La photo est conservée.");
      nom.focus();
      setTimeout(function () { if (submitBtn) { submitBtn.disabled = false; submitBtn.textContent = "Enregistrer l'arrivée"; } }, 10);
    }
  });

  function lireCin() {
    if (!photoInput.files || !photoInput.files[0]) return;
    var mine = ++ocrSeq;
    
    setStatus("", "Lecture du CIN en cours…");

    var fd = new FormData();
    fd.append("photo", photoInput.files[0]);

    var ctrl = window.AbortController ? new AbortController() : null;
    var stop = setTimeout(function () { if (ctrl) ctrl.abort(); }, 60000);

    fetch("/api/ocr", {
      method: "POST",
      body: fd,
      signal: ctrl ? ctrl.signal : undefined,
      credentials: "same-origin",
      headers: { "X-CSRFToken": csrf, Accept: "application/json" }
    })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
      .then(function (x) {
        clearTimeout(stop);
        if (mine !== ocrSeq) return;
        var j = x.j;
        if (!x.ok) { setStatus("warn", j.erreur || "Lecture impossible. Saisissez le nom."); return; }

        if (j.existant) { choose(j.existant, true); ocrStatus.hidden = true; return; }

        var rot = document.getElementById("rotation"); if (rot) rot.value = j.rotation || 0;
        if (j.cin) cinInput.value = j.cin;
        if (j.type_piece && typeSel) typeSel.value = j.type_piece;
        if (j.nom && !nom.value.trim()) nom.value = j.nom;

        var t = (j.type_piece || "Pièce") + " : ";
        if (j.nom && j.incertain) setStatus("warn", t + "nom deviné (aucune étiquette sur cette pièce) : vérifiez-le et corrigez si besoin.", j.texte);
        else if (j.cin && j.nom) setStatus("ok", t + "nom et numéro lus. Vérifiez-les avant d'enregistrer.", j.texte);
        else if (j.cin) setStatus("warn", t + "numéro lu, mais pas le nom : saisissez-le (ou refaites la photo).", j.texte);
        else if (j.nom) setStatus("warn", t + "nom lu, numéro non trouvé : saisissez-le si besoin, ou continuez sans.", j.texte);
        else setStatus("warn", "Lecture impossible : saisissez le nom (photo plus nette, sans reflet, si vous voulez réessayer). Vous pouvez enregistrer quand même.", j.texte);
      })
      .catch(function () {
        clearTimeout(stop);
        if (mine !== ocrSeq) return;
        setStatus("warn", "La lecture a pris trop de temps ou a échoué. Saisissez le nom manuellement : vous pouvez enregistrer.");
      });
  }

  // ---------- Motifs : liste déroulante + bouton « + » ----------
  var motifSel = document.getElementById("motif");
  var motifAdd = document.getElementById("motif-add");
  var motifBox = document.getElementById("motif-new");
  var motifInput = document.getElementById("motif-new-input");
  var motifSave = document.getElementById("motif-save");
  var motifCancel = document.getElementById("motif-cancel");
  var motifMsg = document.getElementById("motif-msg");

  function motifMessage(texte, erreur) {
    motifMsg.hidden = !texte;
    motifMsg.textContent = texte || "";
    motifMsg.style.color = erreur ? "var(--err)" : "";
  }

  function ouvrirMotif(ouvert) {
    motifBox.hidden = !ouvert;
    motifAdd.setAttribute("aria-expanded", ouvert ? "true" : "false");
    motifMessage("");
    if (ouvert) { motifInput.value = ""; motifInput.focus(); } else { motifAdd.focus(); }
  }

  function enregistrerMotif() {
    var texte = motifInput.value.trim();
    if (texte.length < 3) { motifMessage("Au moins 3 caractères.", true); return; }
    motifSave.disabled = true;
    fetch("/api/motifs", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf, Accept: "application/json" },
      body: JSON.stringify({ motif: texte })
    })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
      .then(function (x) {
        motifSave.disabled = false;
        if (!x.ok) { motifMessage(x.j.erreur || "Ajout impossible.", true); return; }
        motifSel.innerHTML = "";
        x.j.motifs.forEach(function (m) {
          var o = document.createElement("option");
          o.value = m;
          o.textContent = m;
          motifSel.appendChild(o);
        });
        motifSel.value = x.j.motif;
        if (typeof majGroupe === "function") majGroupe();
        motifBox.hidden = true;
        motifMessage(x.j.cree ? "Motif ajouté à la liste." : "Ce motif existe déjà : sélectionné.");
      })
      .catch(function () {
        motifSave.disabled = false;
        motifMessage("Le serveur n'a pas répondu. Réessayez.", true);
      });
  }

  // Visite groupée : affiche « nombre de visiteurs » et « entreprise » (obligatoires dans ce cas)
  var groupeBox = document.getElementById("groupe-box");
  var groupeNb = document.getElementById("nb_visiteurs");
  var groupeEnt = document.getElementById("entreprise");
  if (groupeBox) {
    var stg = document.createElement("style");
    stg.textContent =
      ".groupe-box{display:grid;grid-template-columns:1fr;gap:0 1rem;padding:.9rem 1rem .2rem;margin-bottom:1rem;border:1px solid #dbe3ee;border-radius:12px;background:rgba(20,56,95,.04)}" +
      ".groupe-box[hidden]{display:none}" +
      "@media (min-width:600px){.groupe-box{grid-template-columns:11rem 1fr}}";
    document.head.appendChild(stg);
  }
  function majGroupe() {
    if (!motifSel || !groupeBox) return;
    var m = (motifSel.value || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
    var groupe = m.indexOf("group") !== -1;
    groupeBox.hidden = !groupe;
    groupeNb.required = groupe;
    groupeEnt.required = groupe;
    if (groupe && !groupeNb.value) { groupeNb.focus(); }
  }
  if (motifSel && groupeBox) {
    motifSel.addEventListener("change", majGroupe);
    // le bouton « + » change la valeur par programme : on surveille aussi la liste elle-même
    new MutationObserver(majGroupe).observe(motifSel, { childList: true });
    majGroupe();
  }

  if (motifSel && motifAdd) {
    motifAdd.addEventListener("click", function () { ouvrirMotif(motifBox.hidden); });
    motifCancel.addEventListener("click", function () { ouvrirMotif(false); });
    motifSave.addEventListener("click", enregistrerMotif);
    motifInput.addEventListener("keydown", function (e) {
      if (e.key === "Enter") { e.preventDefault(); enregistrerMotif(); }       // ne soumet pas le formulaire
      else if (e.key === "Escape") { e.preventDefault(); ouvrirMotif(false); }
    });
  }

  photoInput.addEventListener("change", function () {
    cinInput.value = "";
    var rot0 = document.getElementById("rotation"); if (rot0) rot0.value = 0;
    if (typeSel) typeSel.value = "Autre pièce";
    ocrStatus.hidden = true;
    ocrSeq++;  // une lecture encore en cours ne doit plus remplir les champs
    lireCin();
  });
}

// Application installable (nécessite HTTPS)
if ("serviceWorker" in navigator && location.protocol === "https:") {
  navigator.serviceWorker.register("/sw.js").catch(function () {});
}
