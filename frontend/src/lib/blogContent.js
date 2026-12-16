/**
 * Kepoli blog content (super-app level, FR primary).
 *
 * Original articles written for Kepoli about running a restaurant in
 * Morocco: QR menus, WhatsApp ordering, POS, cash-on-delivery. No copied
 * text, no invented testimonials or results. Slugs must stay in sync
 * with backend/config/sitemap.py STATIC_PUBLIC_PATHS.
 *
 * AdSense note: no ad code or units anywhere until the Kepoli site is
 * approved on its OWN AdSense account (never a shared account). See
 * docs/KEPOLI_ADSENSE_READINESS.md.
 */

export const BLOG_CATEGORIES = [
  { slug: "menu-digital", label: "Menu digital" },
  { slug: "commandes", label: "Commandes" },
  { slug: "gestion", label: "Gestion" },
  { slug: "paiement", label: "Paiement" },
];

export const BLOG_ARTICLES = [
  {
    slug: "menu-qr-restaurant-maroc",
    category: "menu-digital",
    title: "Menu QR pour restaurant au Maroc : par ou commencer",
    excerpt:
      "Un menu QR bien fait remplace le menu papier fatigue, se met a jour en une minute et ne demande aucune application au client. Voici les etapes concretes pour demarrer sans se tromper.",
    author: "Equipe Kepoli",
    publishedAt: "2026-12-16",
    readingMinutes: 5,
    sections: [
      {
        heading: "Pourquoi le menu papier devient un probleme",
        paragraphs: [
          "Dans beaucoup de restaurants marocains, le menu papier vieillit vite : un prix change, un plat disparait, une photo ne ressemble plus a l'assiette. Reimprimer coute de l'argent et prend des jours, donc on laisse trainer. Le client, lui, voit un menu rature ou des prix qui ne correspondent plus a l'addition, et la confiance baisse avant meme la commande.",
          "Le menu QR regle ce point precis : le client scanne un code pose sur la table ou a l'entree, le menu s'ouvre dans le navigateur du telephone, sans telechargement. Quand un prix change, vous le modifiez une fois et tous les scans suivants voient le nouveau prix.",
        ],
      },
      {
        heading: "Les etapes pour un premier menu QR propre",
        paragraphs: [
          "Commencez petit : vos plats les plus vendus, avec un prix clair et une courte description. Une photo reelle du plat vaut mieux qu'une image generique, car le client commande ce qu'il voit. Ajoutez les categories dans l'ordre ou le client decide : entrees, plats, grillades, boissons, desserts.",
          "Imprimez le QR en grand, avec une phrase simple du type « Scannez pour voir le menu ». Testez-le avec deux ou trois telephones differents, en plein soleil et en interieur, avant de le poser sur toutes les tables. Gardez toujours quelques menus papier pour les clients qui preferent, le QR est un plus, pas une obligation.",
        ],
      },
      {
        heading: "Les erreurs a eviter",
        paragraphs: [
          "La premiere erreur est de mettre un PDF du menu papier derriere le QR : illisible sur telephone, impossible a mettre a jour proprement. La deuxieme est d'oublier les plats en rupture : un plat affiche mais indisponible cree plus de frustration qu'un plat absent. La troisieme est de ne jamais regarder les chiffres : combien de scans, quels plats sont les plus consultes, a quelles heures.",
          "Avec Rostoy, la verticale restaurant de Kepoli, le menu QR, les prix et la disponibilite se gerent depuis le telephone du gerant, et les commandes peuvent arriver sur WhatsApp si vous gardez votre caisse actuelle.",
        ],
      },
    ],
  },
  {
    slug: "commandes-whatsapp-restaurant",
    category: "commandes",
    title: "Commandes WhatsApp pour restaurant : organiser sans perdre de clients",
    excerpt:
      "WhatsApp est deja dans la poche de vos clients. Le probleme n'est pas le canal, c'est l'organisation : messages perdus, adresses incompletes, confirmations oubliees. Voici une methode simple.",
    author: "Equipe Kepoli",
    publishedAt: "2026-12-16",
    readingMinutes: 5,
    sections: [
      {
        heading: "Le vrai probleme des commandes WhatsApp",
        paragraphs: [
          "Recevoir des commandes sur WhatsApp est facile. Les traiter sans erreur pendant le coup de feu est autre chose : un client envoie sa commande en trois messages, un autre oublie son adresse, un troisieme demande le total apres que la cuisine a deja commence. Sans cadre, chaque commande devient une conversation a reconstruire.",
          "La solution n'est pas d'abandonner WhatsApp, que les clients marocains utilisent deja tous les jours, mais de structurer ce qui arrive dessus : un menu clair a consulter, puis une commande composee proprement, avec les plats, les quantites, le nom et le numero.",
        ],
      },
      {
        heading: "Une methode en quatre regles",
        paragraphs: [
          "Premiere regle : un seul numero dedie aux commandes, affiche partout au meme endroit. Deuxieme : repondre vite avec une confirmation courte qui repete la commande et le total, pour que le client valide avant preparation. Troisieme : demander l'adresse complete et un point de repere des le premier message pour la livraison. Quatrieme : annoncer un delai realiste, meme s'il est long, plutot qu'un delai optimiste qu'on ne tient pas.",
          "Quand la commande est composee depuis le menu digital, le message WhatsApp arrive deja structure : le gerant n'a plus qu'a confirmer. C'est exactement le fonctionnement du mode menu seul de Rostoy, pense pour les restaurants qui ont deja leur caisse.",
        ],
      },
      {
        heading: "Mesurer pour ameliorer",
        paragraphs: [
          "Notez chaque semaine le nombre de commandes WhatsApp, les heures de pointe et les plats les plus demandes. Ces trois chiffres suffisent pour decider des horaires, des stocks et des promotions, sans outil complique.",
        ],
      },
    ],
  },
  {
    slug: "caisse-pos-restaurant-maroc",
    category: "gestion",
    title: "Caisse POS ou menu seul : comment choisir pour votre restaurant",
    excerpt:
      "Tout le monde n'a pas besoin d'une caisse complete. Voici comment decider entre un simple menu QR avec commandes WhatsApp et un systeme POS complet, selon votre facon de travailler.",
    author: "Equipe Kepoli",
    publishedAt: "2026-12-16",
    readingMinutes: 6,
    sections: [
      {
        heading: "Deux besoins differents",
        paragraphs: [
          "Un restaurant qui a deja sa caisse, son equipe et ses habitudes n'a souvent besoin que d'une chose : un menu digital propre et un canal de commande simple. Payer pour un systeme complet qu'on n'utilisera qu'a moitie est une mauvaise depense.",
          "A l'inverse, un restaurant qui prend les commandes sur papier, qui perd le fil entre la salle, la cuisine et la livraison, et qui ne sait pas en fin de journee ce qui a ete vendu, gagne beaucoup avec une caisse POS : commandes centralisees, ecran cuisine, gestion des tables, rapports de vente.",
        ],
      },
      {
        heading: "Les questions a se poser",
        paragraphs: [
          "Qui prend les commandes aujourd'hui, et ou se perdent-elles ? Avez-vous besoin de suivre les tables et les serveurs ? La livraison fait-elle partie de votre activite quotidienne ? Savez-vous quels plats rapportent vraiment, ou seulement lesquels se vendent ?",
          "Si vos reponses pointent vers le menu et WhatsApp, commencez par la : c'est rapide a mettre en place et peu cher. Si elles pointent vers l'organisation interne, la caisse complete devient rentable par le temps et les erreurs qu'elle evite.",
        ],
      },
      {
        heading: "Commencer petit, evoluer ensuite",
        paragraphs: [
          "L'avantage d'une plateforme comme Kepoli est de pouvoir commencer par la verticale restaurant Rostoy en mode menu seul, puis passer a la caisse complete quand le besoin est prouve, sans changer d'outil ni perdre son menu. Le bon choix est celui qui correspond a votre semaine reelle, pas a une brochure.",
        ],
      },
    ],
  },
  {
    slug: "paiement-especes-cod-restaurant",
    category: "paiement",
    title: "Paiement en especes a la livraison : reduire les refus et les pertes",
    excerpt:
      "Le paiement a la livraison reste la norme au Maroc. Bien organise, il rassure le client sans mettre le restaurant en danger. Voici les pratiques qui limitent les commandes refusees.",
    author: "Equipe Kepoli",
    publishedAt: "2026-12-16",
    readingMinutes: 5,
    sections: [
      {
        heading: "Pourquoi les clients preferent payer a la livraison",
        paragraphs: [
          "Beaucoup de clients marocains n'ont pas de carte bancaire, ou ne veulent pas payer avant de voir leur commande. Le paiement en especes a la livraison leve ce frein : le client commande sans risque, le restaurant encaisse a la remise. C'est pour cela que ce mode reste dominant dans la restauration et le commerce en ligne au Maroc.",
          "Le risque pour le restaurant est connu : commande preparee, livreur deplace, client absent ou qui refuse. Chaque refus coute le plat, le temps et le trajet.",
        ],
      },
      {
        heading: "Confirmer avant de preparer",
        paragraphs: [
          "La regle la plus efficace est simple : confirmer chaque commande par un appel ou un message avant de lancer la preparation, surtout pour les nouveaux clients et les gros montants. Une confirmation de trente secondes evite la majorite des refus.",
          "Annoncez aussi clairement les frais de livraison et le minimum de commande avant la confirmation, pour qu'il n'y ait aucune surprise a la porte. Et gardez une trace des numeros qui refusent sans raison : au bout de deux refus, demandez un acompte ou refusez la commande suivante.",
        ],
      },
      {
        heading: "Organiser l'encaissement",
        paragraphs: [
          "Le livreur doit partir avec de la monnaie, un total clair par commande et une consigne simple : encaisser, puis confirmer la remise. En fin de journee, rapprochez les commandes livrees et l'argent recu, commande par commande. Ce rapprochement quotidien, meme sur un cahier, evite les ecarts qui s'accumulent en silence.",
        ],
      },
    ],
  },
  {
    slug: "photos-menu-qui-vendent",
    category: "menu-digital",
    title: "Photos de menu qui donnent faim : guide pratique sans photographe",
    excerpt:
      "Pas besoin d'un studio pour de bonnes photos de plats. Lumiere naturelle, assiette propre, angle simple : les gestes qui changent vraiment l'envie de commander.",
    author: "Equipe Kepoli",
    publishedAt: "2026-12-16",
    readingMinutes: 4,
    sections: [
      {
        heading: "La lumiere avant tout",
        paragraphs: [
          "La difference entre une photo appetissante et une photo triste est presque toujours la lumiere. Placez l'assiette pres d'une fenetre, en lumiere du jour indirecte, et coupez le flash du telephone. Evitez les neons jaunes du soir qui donnent aux plats une couleur malade.",
          "Nettoyez le bord de l'assiette, retirez ce qui traine autour, et photographiez le plat tel qu'il est servi au client. Une photo honnete qui ressemble a l'assiette recue cree plus de confiance qu'une image retouchee qui promet trop.",
        ],
      },
      {
        heading: "Angles et cadrage",
        paragraphs: [
          "Deux angles fonctionnent pour presque tout : de dessus pour les plats plats comme les pizzas et les salades, et a quarante-cinq degres pour les plats en volume comme les tajines et les grillades. Rapprochez-vous : le plat doit remplir l'image.",
          "Gardez le meme fond et la meme distance pour tous les plats. Un menu ou chaque photo a le meme style parait professionnel, meme pris au telephone.",
        ],
      },
      {
        heading: "Mettre a jour sans tout refaire",
        paragraphs: [
          "Photographiez d'abord vos dix plats les plus vendus. Ajoutez les autres au fil des semaines, quand un plat sort bien de la cuisine. Sur un menu digital, remplacer une photo prend une minute : profitez-en quand une recette ou une presentation change.",
        ],
      },
    ],
  },
  {
    slug: "fideliser-clients-restaurant",
    category: "gestion",
    title: "Fideliser les clients de son restaurant sans gros budget",
    excerpt:
      "Un client qui revient coute moins cher qu'un nouveau client. Regularite, reconnaissance et petits gestes : ce qui fait revenir les gens dans un restaurant de quartier.",
    author: "Equipe Kepoli",
    publishedAt: "2026-12-16",
    readingMinutes: 5,
    sections: [
      {
        heading: "La regularite d'abord",
        paragraphs: [
          "Les clients reviennent quand ils savent ce qu'ils vont trouver : le meme gout, le meme accueil, des horaires tenus. Un plat signature qui change de gout chaque semaine fait plus de mal qu'un menu court mais constant. Notez vos recettes et vos portions pour que le resultat ne depende pas de qui est en cuisine.",
        ],
      },
      {
        heading: "Reconnaitre les habitues",
        paragraphs: [
          "Retenir le prenom d'un habitue, sa table preferee ou sa commande habituelle ne coute rien et vaut beaucoup. Sur WhatsApp, un message court et utile — un nouveau plat, un horaire special pendant le Ramadan, une fermeture exceptionnelle — garde le contact sans harceler. Un message par semaine suffit, et seulement quand il apporte quelque chose.",
        ],
      },
      {
        heading: "Donner une raison de revenir",
        paragraphs: [
          "Un plat du jour qui tourne, une petite attention apres plusieurs visites, un menu qui evolue avec les saisons : les raisons de revenir se construisent. Suivez simplement combien de clients reviennent chaque semaine ; si le chiffre monte, vos gestes fonctionnent.",
          "Les outils digitaux aident a ne rien oublier : historique des commandes, plats preferes, jours de pointe. Mais l'essentiel reste humain : un client bien recu, qui mange ce qu'on lui a promis, revient et amene du monde.",
        ],
      },
    ],
  },
];

export function blogArticleBySlug(slug) {
  return BLOG_ARTICLES.find((a) => a.slug === slug) || null;
}

export function blogCategoryLabel(slug) {
  return BLOG_CATEGORIES.find((c) => c.slug === slug)?.label || slug;
}
