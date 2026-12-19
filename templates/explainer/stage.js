(function () {
  "use strict";

  var params = new URLSearchParams(window.location.search);
  var episode = params.get("episode") || "value-investing-01";
  var scenes = null;

  function esc(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function rise(text, delay) {
    return (
      '<span class="rise" style="--d:' +
      delay +
      '">' +
      text +
      "</span>"
    );
  }

  function loadEpisode(cb) {
    if (scenes) {
      cb(scenes);
      return;
    }
    var script = document.createElement("script");
    script.src =
      "./episodes/" + encodeURIComponent(episode) + "/scenes.js?v=1";
    script.onload = function () {
      scenes = window.EXPLAINER_SCENES || null;
      if (!scenes || !scenes.meta || !Array.isArray(scenes.scenes)) {
        document.body.innerHTML =
          '<div style="padding:120px;font-size:42px">未找到分镜数据：' +
          esc(episode) +
          "</div>";
        return;
      }
      cb(scenes);
    };
    script.onerror = function () {
      document.body.innerHTML =
        '<div style="padding:120px;font-size:42px">分镜脚本加载失败：' +
        esc(episode) +
        "</div>";
    };
    document.head.appendChild(script);
  }

  function itemRow(item, index) {
    return (
      '<div class="panel-item">' +
      rise(
        '<span>' +
          esc(item).replace(/\n/g, " ") +
          "</span>",
        index
      ) +
      "</div>"
    );
  }

  function renderHero(scene, index, total) {
    var cards = scene.cards
      .map(function (card, i) {
        var tone = card.tone || "blue";
        return (
          '<div class="conflict-card ' +
          esc(tone) +
          '">' +
          '<div class="conflict-label rise" style="--d:' +
          (index + 1) +
          '">' +
          esc(card.label) +
          "</div>" +
          '<div class="conflict-text rise" style="--d:' +
          (index + 2) +
          '">' +
          esc(card.text) +
          "</div>" +
          "</div>"
        );
      })
      .join("");
    return (
      '<div class="kicker rise" style="--d:0">' +
      esc(scene.kicker) +
      "</div>" +
      '<h1 class="title rise" style="--d:1">' +
      esc(scene.title) +
      "</h1>" +
      (scene.lead
        ? '<p class="lead rise" style="--d:2">' + esc(scene.lead) + "</p>"
        : "") +
      '<div class="hero-cards">' +
      cards +
      "</div>"
    );
  }

  function renderCompare(scene, index) {
    var left = scene.left;
    var right = scene.right;
    var leftItems = (left.items || [])
      .map(function (item, i) {
        return itemRow(item, index + i + 1);
      })
      .join("");
    var rightItems = (right.items || [])
      .map(function (item, i) {
        return itemRow(item, index + i + 1 + left.items.length);
      })
      .join("");
    return (
      '<div class="kicker rise" style="--d:0">' +
      esc(scene.kicker) +
      "</div>" +
      '<h2 class="title rise" style="--d:1">' +
      esc(scene.title) +
      "</h2>" +
      '<div class="compare-grid">' +
      '<div class="compare-panel ' +
      esc(left.tone || "blue") +
      '">' +
      '<div class="panel-tag rise" style="--d:2">' +
      esc(left.label) +
      "</div>" +
      '<div class="panel-title rise" style="--d:3">' +
      esc(left.title) +
      "</div>" +
      '<div class="panel-items">' +
      leftItems +
      "</div>" +
      "</div>" +
      '<div class="compare-vs rise" style="--d:4">VS</div>' +
      '<div class="compare-panel ' +
      esc(right.tone || "gold") +
      '">' +
      '<div class="panel-tag rise" style="--d:5">' +
      esc(right.label) +
      "</div>" +
      '<div class="panel-title rise" style="--d:6">' +
      esc(right.title) +
      "</div>" +
      '<div class="panel-items">' +
      rightItems +
      "</div>" +
      "</div>" +
      "</div>" +
      '<div class="conclusion-bar rise" style="--d:' +
      (index + left.items.length + right.items.length + 7) +
      '">' +
      esc(scene.conclusion) +
      "</div>"
    );
  }

  function renderThreeQ(scene, index) {
    var questions = scene.questions
      .map(function (q, i) {
        return (
          '<div class="question-card">' +
          '<div class="question-no rise" style="--d:' +
          (index + i + 1) +
          '">' +
          esc(q.no) +
          "</div>" +
          '<div class="question-title rise" style="--d:' +
          (index + i + 2) +
          '">' +
          esc(q.title) +
          "</div>" +
          '<div class="question-text rise" style="--d:' +
          (index + i + 3) +
          '">' +
          esc(q.text) +
          "</div>" +
          "</div>"
        );
      })
      .join("");
    var pillars = scene.pillars
      .map(function (p, i) {
        return (
          '<div class="pillar rise" style="--d:' +
          (index + i + 4) +
          '"><strong>' +
          esc(p.title) +
          "</strong>" +
          esc(p.text) +
          "</div>"
        );
      })
      .join("");
    return (
      '<div class="kicker rise" style="--d:0">' +
      esc(scene.kicker) +
      "</div>" +
      '<h2 class="title rise" style="--d:1">' +
      esc(scene.title) +
      "</h2>" +
      '<div class="question-row">' +
      questions +
      "</div>" +
      '<div class="pillars">' +
      pillars +
      "</div>"
    );
  }

  function renderGrid4(scene, index) {
    var cards = scene.items
      .map(function (item, i) {
        return (
          '<div class="grid-card ' +
          esc(item.tone || "blue") +
          '">' +
          '<div class="grid-no rise" style="--d:' +
          (index + i + 1) +
          '">' +
          esc(item.no) +
          "</div>" +
          '<div><div class="grid-title rise" style="--d:' +
          (index + i + 2) +
          '">' +
          esc(item.title) +
          "</div>" +
          '<div class="grid-text rise" style="--d:' +
          (index + i + 3) +
          '">' +
          esc(item.text) +
          "</div></div>" +
          "</div>"
        );
      })
      .join("");
    return (
      '<div class="kicker rise" style="--d:0">' +
      esc(scene.kicker) +
      "</div>" +
      '<h2 class="title rise" style="--d:1">' +
      esc(scene.title) +
      "</h2>" +
      '<div class="grid4">' +
      cards +
      "</div>" +
      '<div class="conclusion-bar rise" style="--d:' +
      (index + scene.items.length + 3) +
      '">' +
      esc(scene.conclusion) +
      "</div>"
    );
  }

  function renderStatement(scene, index) {
    var stats = scene.stats
      .map(function (s, i) {
        return (
          '<div class="stat rise" style="--d:' +
          (index + i + 2) +
          '"><div class="stat-value">' +
          esc(s.value) +
          "</div>" +
          '<div class="stat-label">' +
          esc(s.label) +
          "</div></div>"
        );
      })
      .join("");
    return (
      '<div class="kicker rise" style="--d:0">' +
      esc(scene.kicker) +
      "</div>" +
      '<div class="statement-wrap">' +
      '<div class="statement-quote rise" style="--d:1">' +
      scene.quote +
      "</div>" +
      '<div class="stats">' +
      stats +
      "</div>" +
      "</div>"
    );
  }

  function renderFormula(scene, index) {
    var contrasts = scene.contrasts
      .map(function (c, i) {
        return (
          '<div class="contrast-card ' +
          esc(c.tone || "red") +
          '">' +
          '<div class="contrast-label rise" style="--d:' +
          (index + i + 2) +
          '">' +
          esc(c.label) +
          "</div>" +
          '<div class="contrast-text rise" style="--d:' +
          (index + i + 3) +
          '">' +
          esc(c.text) +
          "</div></div>"
        );
      })
      .join("");
    return (
      '<div class="kicker rise" style="--d:0">' +
      esc(scene.kicker) +
      "</div>" +
      '<div class="formula-wrap">' +
      '<div class="formula-board rise" style="--d:1">' +
      '<div class="formula-main">' +
      scene.formula +
      "</div>" +
      '<div class="formula-note">' +
      esc(scene.formulaNote) +
      "</div></div>" +
      '<div class="contrast-row">' +
      contrasts +
      "</div></div>"
    );
  }

  function renderMath(scene, index) {
    var steps = scene.steps
      .map(function (s, i) {
        return (
          '<div class="math-step rise" style="--d:' +
          (index + i + 1) +
          '"><div class="math-step-no">' +
          esc(s.no) +
          "</div>" +
          '<div class="math-step-body">' +
          '<div class="math-step-label">' +
          esc(s.label) +
          "</div>" +
          '<div class="math-step-expr">' +
          esc(s.expr) +
          "</div></div>" +
          '<div class="math-step-result">' +
          esc(s.result) +
          "</div></div>"
        );
      })
      .join("");
    return (
      '<div class="kicker rise" style="--d:0">' +
      esc(scene.kicker) +
      "</div>" +
      '<h2 class="title rise" style="--d:1">' +
      esc(scene.title) +
      "</h2>" +
      '<div class="math-grid">' +
      '<div class="math-steps">' +
      steps +
      "</div>" +
      '<div class="math-result rise" style="--d:' +
      (index + scene.steps.length + 2) +
      '">' +
      '<div class="math-result-label">' +
      esc(scene.result.label) +
      "</div>" +
      '<div class="math-result-value">' +
      esc(scene.result.value) +
      "</div>" +
      '<div class="math-result-note">' +
      esc(scene.result.note) +
      "</div></div>" +
      "</div>" +
      '<div class="math-disclaimer rise" style="--d:' +
      (index + scene.steps.length + 3) +
      '">' +
      esc(scene.disclaimer) +
      "</div>"
    );
  }

  function renderSteps3(scene, index) {
    var steps = scene.steps
      .map(function (s, i) {
        return (
          '<div class="step-card">' +
          '<div class="step-no rise" style="--d:' +
          (index + i + 1) +
          '">' +
          esc(s.no) +
          "</div>" +
          '<div class="step-title rise" style="--d:' +
          (index + i + 2) +
          '">' +
          esc(s.title) +
          "</div>" +
          '<div class="step-text rise" style="--d:' +
          (index + i + 3) +
          '">' +
          esc(s.text) +
          "</div></div>"
        );
      })
      .join("");
    return (
      '<div class="kicker rise" style="--d:0">' +
      esc(scene.kicker) +
      "</div>" +
      '<h2 class="title rise" style="--d:1">' +
      esc(scene.title) +
      "</h2>" +
      '<div class="steps-row">' +
      steps +
      "</div>" +
      '<div class="conclusion-bar rise" style="--d:' +
      (index + scene.steps.length + 3) +
      '">' +
      esc(scene.footer) +
      "</div>"
    );
  }

  function renderOutro(scene, index) {
    var pills = scene.points
      .map(function (p, i) {
        return (
          '<span class="outro-pill rise" style="--d:' +
          (index + i + 1) +
          '">' +
          esc(p) +
          "</span>"
        );
      })
      .join("");
    return (
      '<div class="kicker rise" style="--d:0">' +
      esc(scene.kicker) +
      "</div>" +
      '<div class="outro-wrap">' +
      '<div class="title rise" style="--d:1">' +
      esc(scene.title) +
      "</div>" +
      '<div class="outro-points">' +
      pills +
      "</div>" +
      '<div class="next-card rise" style="--d:' +
      (index + scene.points.length + 2) +
      '">' +
      '<div class="next-label rise" style="--d:' +
      (index + scene.points.length + 2) +
      '">' +
      esc(scene.next.label) +
      "</div>" +
      '<div class="next-title rise" style="--d:' +
      (index + scene.points.length + 3) +
      '">' +
      esc(scene.next.title) +
      "</div>" +
      '<div class="next-text rise" style="--d:' +
      (index + scene.points.length + 4) +
      '">' +
      esc(scene.next.text) +
      "</div></div>" +
      '<div class="disclaimer-box rise" style="--d:' +
      (index + scene.points.length + 5) +
      '">' +
      esc(scene.disclaimer) +
      "</div></div>"
    );
  }

  function renderScene(scene) {
    var index = scenes.scenes.findIndex(function (s) {
      return s.id === scene.id;
    });
    var total = scenes.scenes.length;
    var body;
    switch (scene.layout) {
      case "hero": body = renderHero(scene, index, total); break;
      case "compare": body = renderCompare(scene, index); break;
      case "threeq": body = renderThreeQ(scene, index); break;
      case "grid4": body = renderGrid4(scene, index); break;
      case "statement": body = renderStatement(scene, index); break;
      case "formula": body = renderFormula(scene, index); break;
      case "math": body = renderMath(scene, index); break;
      case "steps3": body = renderSteps3(scene, index); break;
      case "outro": body = renderOutro(scene, index); break;
      default: body = '<div style="padding:80px;font-size:42px">未知布局：' + esc(scene.layout) + "</div>";
    }
    var wrapper = document.createElement("div");
    wrapper.className = "scene layout-" + scene.layout;
    wrapper.innerHTML = body;
    return { wrapper: wrapper, index: index, total: total };
  }

  function currentSceneId() {
    return (window.location.hash || "").replace(/^#/, "") || scenes.scenes[0].id;
  }

  function mount() {
    var sceneId = currentSceneId();
    var scene = scenes.scenes.find(function (s) {
      return s.id === sceneId;
    }) || scenes.scenes[0];
    var root = document.querySelector(".stage");
    root.innerHTML = "";
    var rendered = renderScene(scene);
    root.appendChild(rendered.wrapper);
    window.requestAnimationFrame(function () {
      rendered.wrapper.classList.add("is-active");
      var progress = document.querySelector(".progress > span");
      if (progress) {
        progress.style.width =
          Math.round((rendered.index / Math.max(1, rendered.total - 1)) * 100) + "%";
      }
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    var stage = document.createElement("div");
    stage.className = "stage";
    stage.innerHTML =
      '<div class="ambient"><div class="orb orb-a"></div><div class="orb orb-b"></div></div>' +
      '<div class="grid-overlay"></div>' +
      '<div class="scan-line"></div>' +
      '<div class="topbar"><div class="brand"><span class="brand-mark"></span><span>投资流派拆解 · Explainer Stage</span></div><span class="episode-tag"></span></div>' +
      '<div class="footer"><span class="footer-text">所有数字均为示意 · 不构成投资建议</span><div class="progress"><span></span></div></div>';
    document.body.appendChild(stage);

    loadEpisode(function (data) {
      scenes = data;
      var tag = document.querySelector(".episode-tag");
      if (tag) tag.textContent = data.meta.episode + " / " + data.meta.series;
      var brand = document.querySelector(".brand > span:last-child");
      if (brand && data.meta.series) brand.textContent = data.meta.series + " · Explainer Stage";
      var footerText = document.querySelector(".footer-text");
      if (footerText && data.meta.disclaimer) footerText.textContent = data.meta.disclaimer;
      mount();
      window.addEventListener("hashchange", mount);
    });
  });
})();
