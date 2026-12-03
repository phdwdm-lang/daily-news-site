/* Daily issue people, including pre-post-level archives. */
(() => {
  'use strict';

  const array = value => Array.isArray(value) ? value : [];
  const groups = issue => [1, 2].includes(issue.design_contract_version)
    ? ['builders', 'designers'] : ['builders'];
  const people = (issue, group) => array(group === 'builders' ? issue.builders : issue.designers?.people);
  const personId = (group, index) => (group === 'builders' ? 'builder-' : 'designer-') + (index + 1);
  const tabName = {builders: 'Builders', designers: 'Designers'};
  const xSymbol = '<svg viewBox="0 0 24 24" width="15" height="15" fill="currentColor" aria-hidden="true"><path d="M18.9 2H22l-6.8 7.8L23.2 22h-6.3l-5-7.5L5.3 22H2.1l8.3-9.5L2.7 2h6.5l4.5 6.6L18.9 2ZM17.8 20h1.7L8.3 3.9H6.5L17.8 20Z"/></svg>';

  function postsFor(person, group) {
    if (group === 'designers') return array(person.posts);
    if (Array.isArray(person.publication?.posts)) return person.publication.posts;
    return person.publication?.url ? [person.publication] : [];
  }

  function xHandle(url) {
    if (!url) return '';
    const parsed = new URL(url);
    if (!/^(?:www\.|mobile\.)?(?:x|twitter)\.com$/.test(parsed.hostname)) return '';
    return parsed.pathname.match(/^\/(\w{1,15})\/status\/\d+\/?$/)?.[1].toLowerCase() || '';
  }

  function avatar(issue, person, helpers) {
    const src = helpers.assetURL(issue.date, person.avatar);
    return src
      ? `<img class="person-portrait" alt="" draggable="false" src="${helpers.escape(src)}" width="48" height="48">`
      : `<span class="person-portrait person-initial" aria-hidden="true">${helpers.escape(Array.from(person.author || '')[0] || '·')}</span>`;
  }

  function roster(issue, helpers) {
    const seen = new Set();
    const links = [];
    for (const group of groups(issue)) {
      people(issue, group).forEach((person, index) => {
        if (!helpers.assetURL(issue.date, person.avatar)) return;
        const posts = postsFor(person, group);
        const sources = posts.length ? posts : array(person.links);
        const handle = sources.map(post => xHandle(helpers.safeURL(post?.url))).find(Boolean);
        if (!handle || seen.has(handle)) return;
        seen.add(handle);
        const label = helpers.escape(`查看 ${person.author} 的本期动态`);
        links.push(`<li><a href="#${personId(group, index)}" data-person-group="${group}" data-person-index="${index}" aria-label="${label}" title="${label}">${avatar(issue, person, helpers)}</a></li>`);
      });
    }
    return links.length ? `<section class="x-roster" data-people-roster aria-label="本期 X 动态"><h2>本期 X 动态</h2><ul>${links.join('')}</ul></section>` : '';
  }

  function timestamp(value, escape) {
    if (!value || !Number.isFinite(Date.parse(value))) return '';
    const date = new Date(value);
    const local = new Date(date.getTime() + 8 * 3600000).toISOString();
    return `<time datetime="${escape(date.toISOString())}" title="北京时间 ${local.slice(0, 10)} ${local.slice(11, 16)}">${local.slice(5, 10).replace('-', '/')} ${local.slice(11, 16)}</time>`;
  }

  function external(href, copy, label, escape) {
    return `<a href="${escape(href)}" target="_blank" rel="noopener noreferrer" aria-label="${escape(label)}" title="${escape(label)}">${copy}</a>`;
  }

  function postLink(url, author, helpers, title) {
    const href = helpers.safeURL(url);
    if (!href) return '';
    const label = `${author} · ${title || '打开原帖'}`;
    return external(href, xHandle(href) ? xSymbol : helpers.escape(title || '原文 ↗'), label, helpers.escape);
  }

  // Match each X poster to its own media, never by array position.
  function mediaId(url, poster) {
    if (!url) return '';
    const parsed = new URL(url);
    if (parsed.origin !== (poster ? 'https://pbs.twimg.com' : 'https://video.twimg.com')) return '';
    const pattern = poster
      ? /^\/(?:amplify_video|ext_tw_video|tweet_video)_thumb\/([\w-]+)(?:\/|\.)/
      : /^\/(?:amplify_video|ext_tw_video|tweet_video)\/([\w-]+)(?:\/|\.)/;
    return parsed.pathname.match(pattern)?.[1] || '';
  }

  function postMedia(post, date, helpers) {
    const {escape, safeURL, assetURL} = helpers;
    const pictures = array(post.images).map(row => ({
      src: assetURL(date, row?.path),
      caption: [row?.caption, row?.attribution].filter(Boolean).join(' · '),
      posterId: mediaId(safeURL(row?.source_url), true)
    })).filter(picture => picture.src);
    const pieces = [];
    const original = safeURL(post.url);
    for (const record of array(post.media)) {
      const url = safeURL(record?.url);
      const id = mediaId(url, false);
      if (!['video', 'gif'].includes(record?.kind) || !Number.isFinite(Date.parse(record.verified_at)) ||
          !id || !/\.mp4$/i.test(new URL(url).pathname)) continue;
      const index = pictures.findIndex(picture => picture.posterId === id);
      const poster = index >= 0 ? pictures.splice(index, 1)[0] : null;
      const caption = record.kind === 'gif' ? '原帖动图' : '原帖视频';
      pieces.push(`<video controls playsinline preload="none" aria-label="${caption}" src="${escape(url)}"${poster ? ` poster="${escape(poster.src)}"` : ''}>${original ? external(original, '打开原帖播放', '打开原帖播放', escape) : ''}</video>`);
    }
    for (const picture of pictures) {
      const img = `<img loading="lazy" decoding="async" src="${escape(picture.src)}" alt="${escape(picture.caption || '原帖配图')}">`;
      if (picture.posterId && original) {
        pieces.push(external(original, img + '<span class="person-play">原帖播放 ↗</span>', '打开原帖播放视频或动图', escape));
      } else {
        pieces.push(`<button type="button" aria-haspopup="dialog" data-designer-image="${escape(picture.src)}" data-caption="${escape(picture.caption)}" aria-label="${escape(picture.caption ? '查看大图：' + picture.caption : '查看大图')}">${img}</button>`);
      }
    }
    return pieces.length ? `<div class="person-media" data-columns="${pieces.length === 1 ? 1 : 2}">${pieces.join('')}</div>` : '';
  }

  function paragraphCopy(paragraphs, person, helpers) {
    const copy = helpers.text || helpers.escape;
    return array(paragraphs).filter(Boolean).map(value =>
      `<p>${helpers.highlightedText ? helpers.highlightedText(value, person.highlights) : copy(value)}</p>`
    ).join('');
  }

  function workLinks(post, person, {safeURL, escape}) {
    const urls = [...new Set(array(post.work_urls).map(safeURL))]
      .filter(url => url && url !== safeURL(post.url));
    if (!urls.length) return '';
    const titles = new Map();
    for (const link of [...array(person.links), ...array(post.links)]) {
      const title = [link?.text, link?.title].find(value => typeof value === 'string' && value.trim());
      if (title) titles.set(safeURL(link.url), title.trim());
    }
    const anchors = urls.map(url => {
      let label = titles.get(url);
      if (!label) {
        const {host, pathname} = new URL(url);
        let path = pathname.replace(/\/+$/, '');
        // A linked URL can have malformed percent escapes. Its original path is still usable.
        try { path = decodeURI(path); } catch {}
        label = host.replace(/^www\./, '') + path;
      }
      return external(url, escape(label) + ' ↗', label, escape);
    });
    return `<div class="person-works">${anchors.join('')}</div>`;
  }

  function entry(post, date, person, helpers, sourceTitle) {
    const {escape} = helpers;
    const labels = {reply: '回复', quote: '引用', repost: '转发'};
    const attribution = Object.hasOwn(labels, post.attribution) ? labels[post.attribution] : '';
    const time = timestamp(post.published_at, escape);
    const link = postLink(post.url, person.author, helpers, sourceTitle);
    return `<div class="person-entry"><div class="person-entry-meta">${time}${attribution ? `<span>${attribution}</span>` : ''}${link}</div>${paragraphCopy(post.paragraphs, person, helpers)}${postMedia(post, date, helpers)}${workLinks(post, person, helpers)}</div>`;
  }

  function personCopy(person, group, date, helpers) {
    const {safeURL} = helpers;
    const posts = postsFor(person, group);
    const legacyLinks = new Map(array(person.links).map(link => [safeURL(link?.url), link?.text]).filter(([url]) => url));
    const postURLs = posts.map(post => safeURL(post?.url));
    const linked = posts.length && postURLs.every(Boolean) && new Set(postURLs).size === posts.length &&
      (group === 'designers' || !legacyLinks.size || postURLs.every(url => legacyLinks.has(url)));
    const perPost = linked && posts.every(post => array(post.paragraphs).length);
    const workURLs = new Set(posts.flatMap(post => array(post.work_urls).map(safeURL)));
    const sourceCount = [...legacyLinks.keys()].filter(url => !workURLs.has(url)).length;
    const single = linked && posts.length === 1 && sourceCount <= 1;
    const entries = [];
    if (perPost || single) {
      for (const post of posts) {
        const paragraphs = array(post.paragraphs).length ? post.paragraphs : person.paragraphs;
        entries.push(entry({...post, paragraphs}, date, person, helpers, legacyLinks.get(safeURL(post.url))));
      }
    } else {
      // Historical multiple-post editions only have a single author-level summary.
      const text = paragraphCopy(person.paragraphs, person, helpers);
      const combined = posts.length > 1 || sourceCount > 1;
      if (text) entries.push(`<div class="person-summary">${combined ? '<small>多帖综述</small>' : ''}${text}</div>`);
      for (const post of posts) entries.push(entry({...post, paragraphs: []}, date, person, helpers, legacyLinks.get(safeURL(post.url))));
    }
    const displayedURLs = new Set([...postURLs, ...workURLs]);
    const extras = [...legacyLinks].filter(([url]) => !displayedURLs.has(url));
    if (extras.length) entries.push(`<div class="person-works">${extras.map(([url, title]) => postLink(url, person.author, helpers, title)).join('')}</div>`);
    return `<div role="group" aria-label="作者内容 · 中文整理">${entries.join('')}</div>`;
  }

  function groupMarkup(issue, group, helpers, inactive) {
    const {escape} = helpers;
    const actors = people(issue, group);
    const buttons = actors.map((person, index) => {
      const image = avatar(issue, person, helpers);
      const id = personId(group, index);
      const role = person.role || (person.handle ? '@' + person.handle : '');
      return `<button type="button" class="person-choice" data-person-choice="${index}" aria-controls="${id}" aria-label="查看 ${escape(person.author)}" aria-pressed="${index === 0}" tabindex="${index === 0 ? 0 : -1}">${image}<span class="person-bio"><strong>${escape(person.author)}</strong>${role ? `<small>${escape(role)}</small>` : ''}</span></button>`;
    });
    const cards = actors.map((person, index) =>
      `<article class="person-sheet" id="${personId(group, index)}" data-person-sheet="${index}" aria-label="${escape(person.author)} 的动态"${index ? ' hidden inert' : ''}>${personCopy(person, group, issue.date, helpers)}</article>`
    ).join('');
    const period = issue.design_contract_version === 2 ? '本轮' : '昨日';
    const messages = {success: '本期未选入设计作品。', no_updates: `${period}没有新作品。`, partial: '本期暂无已核对的设计师动态。', failed: `${period}动态暂时无法读取。`, not_configured: '设计师来源尚未启用。'};
    const body = actors.length
      ? `<div class="person-rail"><div class="person-current">${buttons[0]}</div><div class="person-candidates">${buttons.slice(1).join('')}</div></div><div class="person-track" tabindex="0" aria-label="左右滑动或按方向键切换人物">${cards}</div>`
      : `<p class="design-source-status" role="status">${group === 'builders' ? '本期没有 AI 创作者动态。' : messages[issue.designers?.status] || '设计师动态暂不可用。'}</p>`;
    return `<div class="person-panel" id="people-panel-${group}" role="tabpanel" aria-labelledby="people-tab-${group}"${inactive ? ' hidden inert' : ''}>${body}</div>`;
  }

  function render(issue, helpers) {
    const names = groups(issue);
    if (names.length === 1 && !people(issue, 'builders').length) return '';
    const tabs = names.map((group, index) =>
      `<button type="button" role="tab" data-people-group="${group}" id="people-tab-${group}" aria-controls="people-panel-${group}" aria-selected="${index === 0}" tabindex="${index === 0 ? 0 : -1}">${tabName[group]}</button>`
    ).join('');
    return `<section id="builders" class="person-section"><div class="section-heading"><h2>人物动态</h2></div><div class="person-surface"><div class="person-tabs" role="tablist" aria-label="人物类别">${tabs}</div>${names.map((group, index) => groupMarkup(issue, group, helpers, index !== 0)).join('')}</div></section>`;
  }

  function bindGestures(track, move, win, signal) {
    let wheelAt = -Infinity, distance = 0, lastDelta = 0, handled = false, slowing = false;
    let pointer = null, suppressClick = false;
    track.addEventListener('wheel', event => {
      const shifted = event.shiftKey && !event.deltaX;
      const dx = shifted ? event.deltaY : event.deltaX;
      const dy = shifted ? 0 : event.deltaY;
      if (event.ctrlKey || event.target.closest('video') || Math.abs(dx) <= Math.abs(dy) * 1.2) return;
      event.preventDefault();
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? track.clientWidth : 1;
      const delta = dx * unit, amount = Math.abs(delta), previous = Math.abs(lastDelta);
      if (amount < 1) return;
      const gap = event.timeStamp - wheelAt;
      // A second active stroke can accelerate before the previous momentum fades out.
      const reversed = Math.sign(delta) !== Math.sign(lastDelta) && amount >= 5;
      const pushedAgain = slowing && amount >= Math.max(7, previous * 1.3 + 2);
      const newStroke = gap >= 42 && amount >= Math.max(9, previous * .98);
      if (gap > 145 || reversed || (handled && (pushedAgain || newStroke))) {
        distance = 0;
        handled = slowing = false;
      } else if (handled && amount < previous * .84) {
        slowing = true;
      }
      wheelAt = event.timeStamp;
      if (amount >= 5 || Math.sign(delta) === Math.sign(lastDelta)) lastDelta = delta;
      if (handled) return;
      distance += delta;
      if (Math.abs(distance) >= 50) {
        handled = true;
        move(Math.sign(distance));
      }
    }, {passive: false, signal});
    track.addEventListener('pointerdown', event => {
      if (!event.isPrimary || event.button !== 0) return;
      suppressClick = false;
      if (event.target.closest('video,input') || (event.pointerType === 'mouse' && event.target.closest('a,button'))) return;
      if (event.target.closest('button:not([data-designer-image])')) return;
      pointer = {id: event.pointerId, x: event.clientX, y: event.clientY};
    }, {signal});
    win.addEventListener('pointerup', event => {
      if (pointer?.id !== event.pointerId) return;
      const dx = pointer.x - event.clientX, dy = pointer.y - event.clientY;
      pointer = null;
      if (event.pointerType === 'mouse' && !win.getSelection()?.isCollapsed) return;
      if (Math.abs(dx) < 42 || Math.abs(dx) <= Math.abs(dy) * 1.12) return;
      suppressClick = true;
      move(Math.sign(dx));
    }, {signal});
    win.addEventListener('pointercancel', event => {
      if (pointer?.id === event.pointerId) pointer = null;
    }, {signal});
    track.addEventListener('click', event => {
      if (suppressClick && event.detail) { event.stopPropagation(); event.preventDefault(); }
      suppressClick = false;
    }, {capture: true, signal});
  }

  function bindCandidateStrip(strip, win, signal) {
    let drag = null, dragged = false;
    const fade = () => {
      strip.classList.toggle('can-scroll-left', strip.scrollLeft > 1);
      strip.classList.toggle('can-scroll-right', strip.scrollWidth - strip.clientWidth - strip.scrollLeft > 1);
    };
    const observer = win.ResizeObserver && new win.ResizeObserver(fade);
    observer?.observe(strip);
    signal.addEventListener('abort', () => observer?.disconnect(), {once: true});
    strip.addEventListener('scroll', fade, {passive: true, signal});
    strip.addEventListener('dragstart', event => event.preventDefault(), {signal});
    strip.addEventListener('pointerdown', event => {
      dragged = false;
      if (event.pointerType !== 'mouse' || event.button !== 0 || strip.scrollWidth <= strip.clientWidth) return;
      drag = {x: event.clientX, start: strip.scrollLeft, id: event.pointerId};
    }, {signal});
    strip.addEventListener('pointermove', event => {
      if (!drag || event.pointerId !== drag.id || !(event.buttons & 1)) return;
      const dx = event.clientX - drag.x;
      if (!dragged && Math.abs(dx) < 5) return;
      if (!dragged) strip.setPointerCapture(event.pointerId);
      dragged = true;
      strip.scrollLeft = drag.start - dx;
    }, {signal});
    for (const name of ['pointerup', 'pointercancel']) win.addEventListener(name, () => { drag = null; }, {signal});
    strip.addEventListener('click', event => {
      if (dragged && event.detail) { event.preventDefault(); event.stopPropagation(); }
    }, {capture: true, signal});
    fade();
    return fade;
  }

  function bindPanel(panel, win, signal) {
    const choices = [...panel.querySelectorAll('.person-choice')];
    const cards = [...panel.querySelectorAll('.person-sheet')];
    if (!cards.length) return {select() {}, move() {}, stop() {}, current: () => 0};
    const rail = panel.querySelector('.person-rail'), slot = panel.querySelector('.person-current');
    const strip = panel.querySelector('.person-candidates'), track = panel.querySelector('.person-track');
    const fade = bindCandidateStrip(strip, win, signal);
    const reduced = win.matchMedia('(prefers-reduced-motion: reduce)');
    let current = 0, flight = null, slide = null;
    const stopSlide = () => {
      if (!slide) return;
      const old = slide;
      slide = null;
      old.outgoing.hidden = true;
      old.outgoing.classList.remove('person-leaving');
      old.animations.forEach(animation => animation.cancel());
    };
    function stop() {
      stopSlide();
      if (!flight) return;
      const old = flight;
      flight = null;
      old.animation.cancel();
      old.overlay.remove();
      rail.classList.remove('person-flying');
      choices[old.index].classList.remove('departed');
    }
    function change(index, direction, animate, focus) {
      stop();
      if (index !== current) {
        const outgoing = cards[current], incoming = cards[index];
        const height = track.offsetHeight;
        const nextSibling = choices.slice(current + 1).find(choice => choice.parentNode === strip);
        strip.insertBefore(choices[current], nextSibling || null);
        choices[current].setAttribute('aria-pressed', 'false');
        choices[current].tabIndex = -1;
        slot.append(choices[index]);
        choices[index].setAttribute('aria-pressed', 'true');
        choices[index].tabIndex = 0;
        current = index;
        outgoing.querySelectorAll('video').forEach(video => video.pause());
        outgoing.inert = outgoing.hidden = true;
        incoming.inert = incoming.hidden = false;
        if (animate && !reduced.matches && incoming.animate && height) {
          outgoing.hidden = false;
          outgoing.classList.add('person-leaving');
          const timing = {duration: 230, easing: 'cubic-bezier(.25,.1,.25,1)', fill: 'both'};
          const animations = [
            incoming.animate([{transform: `translateX(${direction * 100}%)`}, {transform: 'none'}], timing),
            outgoing.animate([{transform: 'none'}, {transform: `translateX(${-direction * 100}%)`}], timing),
            track.animate([{height: height + 'px'}, {height: incoming.offsetHeight + 'px'}], timing)
          ];
          const activeSlide = slide = {outgoing, animations};
          animations[0].finished.then(() => { if (activeSlide === slide) stopSlide(); }, () => {});
        }
        fade();
      }
      if (focus) choices[index].focus({preventScroll: true});
    }
    function select(index, {focus = false, animate = true} = {}) {
      if (!Number.isInteger(index) || !choices[index]) return;
      stop();
      if (index === current || !animate || reduced.matches) return change(index, 1, false, focus);
      const portrait = choices[index].querySelector('.person-portrait');
      const from = portrait.getBoundingClientRect(), to = choices[current].querySelector('.person-portrait').getBoundingClientRect();
      if (!portrait.animate || !from.width || !to.width) return change(index, 1, false, focus);
      const base = rail.getBoundingClientRect(), clip = strip.getBoundingClientRect();
      const originX = Math.max(clip.left, Math.min(from.left, clip.right - from.width));
      const overlay = portrait.cloneNode(true);
      overlay.classList.add('person-flight');
      overlay.setAttribute('aria-hidden', 'true');
      Object.assign(overlay.style, {left: (originX - base.left) + 'px', top: (from.top - base.top) + 'px', width: from.width + 'px', height: from.height + 'px'});
      rail.append(overlay);
      choices[index].classList.add('departed');
      rail.classList.add('person-flying');
      const animation = overlay.animate([{transform: 'none'}, {transform: `translate(${to.left - originX}px,${to.top - from.top}px) scale(${to.width / from.width})`}], {duration: 220, fill: 'both', easing: 'cubic-bezier(.28,.04,.24,1)'});
      flight = {index, overlay, animation};
      animation.finished.then(() => {
        if (flight?.animation === animation) change(index, 1, true, focus);
      }, () => {});
    }
    const move = direction => {
      const index = ((flight?.index ?? current) + direction + choices.length) % choices.length;
      change(index, direction, true, false);
    };
    rail.addEventListener('click', event => {
      const choice = event.target.closest('[data-person-choice]');
      if (choice) select(Number(choice.dataset.personChoice), {focus: true});
    }, {signal});
    panel.addEventListener('keydown', event => {
      if (event.defaultPrevented || event.altKey || event.metaKey || event.ctrlKey || event.shiftKey) return;
      if (!event.target.closest('[data-person-choice]') && event.target !== track) return;
      const start = flight?.index ?? current;
      const next = {ArrowLeft: (start + choices.length - 1) % choices.length, ArrowRight: (start + 1) % choices.length, Home: 0, End: choices.length - 1};
      if (!Object.hasOwn(next, event.key)) return;
      event.preventDefault();
      if (event.target === track) change(next[event.key], event.key === 'ArrowLeft' || event.key === 'Home' ? -1 : 1, true, false);
      else select(next[event.key], {focus: true});
    }, {signal});
    if (choices.length > 1) bindGestures(track, move, win, signal);
    return {select, move, stop, current: () => current};
  }

  function bind(section, {roster: rosterNode} = {}) {
    const win = section.ownerDocument.defaultView;
    const controller = new win.AbortController();
    const {signal} = controller;
    const tabs = [...section.querySelectorAll('[data-people-group]')];
    const panels = tabs.map(tab => section.querySelector('#' + tab.getAttribute('aria-controls')));
    const tracks = panels.map(panel => bindPanel(panel, win, signal));
    function show(index) {
      tabs.forEach((tab, i) => {
        const active = i === index;
        if (!active && !panels[i].hidden) {
          tracks[i].stop();
          panels[i].querySelectorAll('video').forEach(video => video.pause());
        }
        tab.setAttribute('aria-selected', String(active));
        tab.tabIndex = active ? 0 : -1;
        panels[i].hidden = panels[i].inert = !active;
      });
    }
    function select(group, index, options) {
      const at = tabs.findIndex(tab => tab.dataset.peopleGroup === group);
      if (at < 0) return;
      show(at);
      tracks[at].select(index, options);
    }
    tabs.forEach((tab, i) => {
      tab.addEventListener('click', () => show(i), {signal});
      tab.addEventListener('keydown', event => {
        const next = {ArrowLeft: (i + tabs.length - 1) % tabs.length, ArrowRight: (i + 1) % tabs.length, Home: 0, End: tabs.length - 1};
        if (!Object.hasOwn(next, event.key)) return;
        event.preventDefault();
        show(next[event.key]);
        tabs[next[event.key]].focus();
      }, {signal});
    });
    rosterNode?.addEventListener('click', event => {
      const link = event.target.closest('[data-person-group][data-person-index]');
      if (!link || event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
      event.preventDefault();
      if (win.location.hash !== link.hash) win.history.pushState(win.history.state, '', link.hash);
      select(link.dataset.personGroup, Number(link.dataset.personIndex), {animate: false, focus: true});
      section.scrollIntoView({block: 'start', behavior: 'instant'});
    }, {signal});
    return {select, cleanup() {
      controller.abort();
      tracks.forEach(track => track.stop());
      section.querySelectorAll('video').forEach(video => video.pause());
    }};
  }

  globalThis.DailyBriefPeople = {render, roster, bind};
})();
