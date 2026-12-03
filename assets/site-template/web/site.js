/* A fixed client: daily publishing only changes the issue API and its assets. */
(() => {
  'use strict';
  const list = value => Array.isArray(value) ? value : [];
  const string = value => value == null ? '' : String(value);
  const escape = value => string(value).replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  const plainText = value => string(value).replace(/\[([^\]]+)\]\([^)]+\)/g, '$1').replace(/\*\*/g, '').replace(/([A-Za-z0-9%])([\u4e00-\u9fff])/g, '$1 $2').replace(/([\u4e00-\u9fff])([A-Za-z0-9])/g, '$1 $2');
  const text = value => escape(plainText(value));
  const validDate = value => typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value) && !Number.isNaN(Date.parse(value)) && new Date(value + 'T00:00:00Z').toISOString().slice(0, 10) === value;
  function safeURL(value) {
    if (typeof value !== 'string' || !/^https?:\/\//i.test(value)) return '';
    try { const url = new URL(value); return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password ? url.href : ''; } catch { return ''; }
  }
  function assetURL(date, value) {
    if (!validDate(date) || typeof value !== 'string' || !value.startsWith('assets/')) return '';
    const parts = value.slice(7).split('/');
    if (!parts.length || parts.some(part => !part || part === '.' || part === '..' || /[\\\x00-\x1f?#]/.test(part))) return '';
    return '/api/issues/' + date + '/assets/' + parts.map(encodeURIComponent).join('/');
  }
  const externalLink = (url, copy, className = '', fullTitle = '') => {
    const href = safeURL(url);
    return href ? `<a${className ? ` class="${escape(className)}"` : ''} href="${escape(href)}"${fullTitle ? ` title="${text(fullTitle)}" aria-label="${text(fullTitle)}"` : ''} target="_blank" rel="noopener noreferrer">${copy}</a>` : `<span${className ? ` class="${escape(className)}"` : ''}>${copy}</span>`;
  };
  const TITLE_LIMITS = {featured:21,personal:25,quick:28,unselected:28,podcast:25};
  function titleUnits(value) {
    let units = 0;
    for (const char of string(value)) {
      const cp = char.codePointAt(0);
      if (/\p{M}/u.test(char) || cp === 0x200D || (cp >= 0xFE00 && cp <= 0xFE0F)) continue;
      if ((cp >= 0x2E80 && cp <= 0xA4CF) || (cp >= 0xAC00 && cp <= 0xD7AF) || (cp >= 0xF900 && cp <= 0xFAFF) || (cp >= 0xFE10 && cp <= 0xFE6F) || (cp >= 0xFF01 && cp <= 0xFF60) || (cp >= 0xFFE0 && cp <= 0xFFE6) || (cp >= 0x1F000 && cp <= 0x1FAFF) || cp >= 0x20000) units += 100;
      else if (/[A-Za-z0-9]/.test(char)) units += 55;
      else units += cp <= 0x7F ? 30 : 65;
    }
    return units/100;
  }
  // Reviewed display-only compatibility for this previously published headline.
  // Originals and source JSON stay immutable; new runs must supply display_title.
  const LEGACY_DISPLAY_TITLES = new Map([
    ['Claude Duet：跨应用晨间简报与主动任务 agent 开放候补预览','Claude Duet：跨应用晨间简报与主动任务候补预览']
  ]);
  const displayTitle = item => typeof item?.display_title === 'string' && item.display_title.trim() ? item.display_title.trim() : LEGACY_DISPLAY_TITLES.get(string(item?.title)) || string(item?.title);
  function podcastEntries(issue) {
    if (!issue?.podcast) return [];
    return [issue.podcast, ...list(issue.additional_podcasts)];
  }
  function auditDisplayTitles(issue) {
    const entries = ['featured','personal','quick','unselected'].flatMap(category => list(issue?.product?.[category]).map((item,index) => ({category,index,item})));
    podcastEntries(issue).forEach((episode,index) => {
      if (issue.feed_content_version === 1 || list(episode.paragraphs).length)
        entries.push({category:'podcast',index,item:{...episode,title:episode.title_zh || episode.title}});
    });
    const rows = entries.map(({category,index,item}) => {
      const title = displayTitle(item), units = titleUnits(title), limit = TITLE_LIMITS[category];
      const explicit = typeof item.display_title === 'string' && Boolean(item.display_title.trim());
      const reason = !title.trim() ? 'empty_title' : /[\r\n…]|\.\.\./.test(title) ? 'incomplete_title' : units > limit ? 'over_limit' : issue.title_contract_version === 1 && !explicit && title !== string(item.title) ? 'needs_explicit_display_title' : null;
      return {category,index,original:string(item.title),display_title:title,units,limit,reason};
    });
    return {passed:rows.every(row => !row.reason),rows,violations:rows.filter(row => row.reason)};
  }
  const image = (date, record, className = '', alt = null, loading = '') => {
    if (!record || typeof record !== 'object') return '';
    const src = assetURL(date, record.path);
    if (!src) return '';
    const width = Number(record.width), height = Number(record.height);
    return `<img draggable="false"${className ? ` class="${escape(className)}"` : ''}${loading === 'lazy' ? ' loading="lazy"' : ''} src="${escape(src)}" alt="${escape(alt == null ? record.caption : alt)}"${Number.isFinite(width) && width > 0 ? ` width="${Math.floor(width)}"` : ''}${Number.isFinite(height) && height > 0 ? ` height="${Math.floor(height)}"` : ''}>`;
  };
  const dateParts = date => {
    const [year, month, day] = date.split('-').map(Number);
    return {year, month, day, label:`${year}年${month}月${day}日`, weekday:'星期' + '日一二三四五六'[new Date(date + 'T00:00:00Z').getUTCDay()]};
  };
  const hasLead = item => Boolean(item?.lead);
  function highlightedText(value,phrases) {
    const plain=plainText(value),matches=[];
    for(const phrase of [...new Set(list(phrases))]) {
      if(typeof phrase!=='string'||phrase.length<2||phrase.length>48||/[<>\r\n]/.test(phrase)||titleUnits(phrase)>16)continue;
      const needle=plainText(phrase);if(!needle)continue;let at=plain.indexOf(needle);
      while(at>=0){matches.push({start:at,end:at+needle.length});at=plain.indexOf(needle,at+needle.length);}
    }
    matches.sort((a,b)=>a.start-b.start||b.end-a.end);
    let at=0,count=0,html='';
    for(const match of matches){if(match.start<at)continue;if(count===2)break;html+=escape(plain.slice(at,match.start))+'<mark class="builder-highlight">'+escape(plain.slice(match.start,match.end))+'</mark>';at=match.end;count++;}
    return html+escape(plain.slice(at));
  }
  const peopleHelpers = {escape, safeURL, assetURL, text, highlightedText};

  const distinctLinks = (rows, primary) => {
    const seen = new Set([safeURL(primary)]);
    return list(rows).filter(row => {
      const url = safeURL(row?.url);
      if (!url || seen.has(url)) return false;
      seen.add(url);
      return true;
    }).map(row => externalLink(row.url,text(row.text || new URL(row.url).hostname)));
  };
  const articleLinks = (rows, primary) => distinctLinks(rows,primary).join(' · ');
  const anchors = ids => ids.map(id => `<span id="${escape(id)}" class="edition-anchor" aria-hidden="true"></span>`).join('');
  function articleHeading(item, estimate) {
    const label = displayTitle(item);
    const duration = Number.isInteger(estimate?.min) && Number.isInteger(estimate.max) && estimate.min > 0 && estimate.min <= estimate.max
      ? ` <small class="edition-time">约 ${estimate.min}–${estimate.max} 分钟</small>` : '';
    return `<h3>${externalLink(item.url,text(label),'story-title-link',item.title)}${duration}</h3>`;
  }
  function pointList(points) {
    const visible = points.filter(point => string(point[1]).trim());
    return visible.length ? '<ul class="reading-points">'+visible.map(([label,body]) =>
      `<li>${label ? `<div><strong>${text(label)}</strong><span>${text(body)}</span></div>` : text(body)}</li>`).join('')+'</ul>' : '';
  }
  function cardPicture(date,media,showCredit = true) {
    const img = image(date,media,'story-picture',null,'lazy');
    return img ? `<figure class="story-media">${img}${showCredit && media.attribution ? `<small>${text(media.attribution)}</small>` : ''}</figure>` : '';
  }
  function section(id,label,body) {
    return body ? {id,label,children:[],html:`<section id="${id}" class="edition-section"><div class="section-heading"><h2>${label}</h2></div>${body}</section>`} : null;
  }

  function sourceMenu(entries,label) {
    return entries.length ? `<details class="card-more" name="edition-sources"><summary aria-label="${escape(label)}" title="${escape(label)}"><span aria-hidden="true">•••</span></summary><div class="card-more-links">${entries.join('')}</div></details>` : '';
  }

  function interestSources(feature, row) {
    const sources = [...list(feature?.sources), ...list(row.sources)];
    const isEdition = href => {
      const url = new URL(href);
      return (['therundownai.beehiiv.com','www.superhuman.ai','superhuman.ai'].includes(url.hostname) && url.pathname.startsWith('/p/')) ||
        (url.hostname === 'tldr.tech' && /^\/ai\/\d{4}-\d{2}-\d{2}\/?$/.test(url.pathname));
    };
    const article = [feature?.url, row.url, ...sources.map(source => source.url)].map(safeURL).find(href => href && isEdition(href));
    const links = [];
    const seen = new Set();
    function add(url, label) {
      const href = safeURL(url);
      if (!href || seen.has(href)) return;
      seen.add(href);
      links.push(externalLink(href, text(label)));
    }
    if (article) add(article, '跳转原刊 ↗');
    for (const source of sources) {
      const href = safeURL(source.url);
      if (!href) continue;
      const editionLabel = /通讯原刊|原刊/.test(source.text || '');
      const community = new URL(href).pathname.replace(/\/$/, '') === '/community';
      if (editionLabel && community) add(href, '来源社区 ↗');
      else if (editionLabel) add(href, '跳转原刊 ↗');
      else if (href !== row.url) add(href, source.text || sourceName(href));
    }
    return sourceMenu(links,'更多来源');
  }

  function interestCards(issue, features, relations, used, ids) {
    const relatedCards = relations.map((row,i) => {
      const ref = row.candidate_ref || row.candidate_id;
      const matches = features.filter(item => ref ? item.candidate_id === ref :
        item.url === row.url && item.title === row.title);
      const feature = matches.length === 1 ? matches[0] : null;
      if (feature) used.add(feature);
      used.add(row);
      const lead = feature?.lead || {};
      const intro = row.core || lead.what;
      const points = pointList([['与我相关',row.relation],['值得一看',lead.interest],['动手实践',row.question]]);
      const menu = interestSources(feature,row);
      const oldAnchors = [...(feature ? [ids.get(feature)] : []),ids.get(row)];
      if (i === 0) oldAnchors.push('personal');
      return `<article class="edition-card">${anchors(oldAnchors)}<div class="card-heading">${articleHeading(row,row.estimated_minutes || lead.estimated_minutes)}${menu}</div>${cardPicture(issue.date,row.image || feature?.image)}<p class="story-intro">${text(intro)}</p>${points}</article>`;
    }).join('');
    if (issue.interest_selection_version !== 1) return relatedCards;
    const interestOnly = features.filter(row => !used.has(row)).map(row => {
      used.add(row);
      const lead = row.lead || {};
      return `<article class="edition-card">${anchors([ids.get(row)])}<div class="card-heading">${articleHeading(row,lead.estimated_minutes)}${interestSources(null,row)}</div>${cardPicture(issue.date,row.image)}<p class="story-intro">${text(lead.what || row.core)}</p>${pointList([['值得一看',lead.interest]])}</article>`;
    });
    return relatedCards + interestOnly.join('');
  }

  function sourceName(url) {
    const host = new URL(url).hostname.replace(/^www\./,'');
    const names = {'cirg.org':'CIRG','therundownai.beehiiv.com':'The Rundown AI','tldr.tech':'TLDR','superhuman.ai':'Superhuman','huggingface.co':'Hugging Face'};
    return Object.hasOwn(names,host) ? names[host] : host;
  }
  function leadStories(overview, candidates) {
    const edited = list(overview?.highlights);
    const references = Array.isArray(overview?.highlights) ? edited : list(overview?.sources);
    // A newsletter URL may point to multiple distinct events. Match only unambiguous legacy rows.
    return references.filter(row => safeURL(row.url) && (row.title || row.text)).slice(0,3).map(row => {
      const matches = candidates.filter(item => row.candidate_id ? item.candidate_id === row.candidate_id :
        safeURL(item.url) === safeURL(row.url));
      const titled = matches.filter(item => item.title === (row.title || row.text));
      const event = matches.length === 1 ? matches[0] : titled.length === 1 ? titled[0] : null;
      return {event,url:row.url,title:row.title || row.text,summary:row.summary || event?.core?.match(/^.+?(?:[。！？]|$)/u)?.[0],
        source:row.source || sourceName(row.url)};
    });
  }
  function overviewMarkup(issue,stories,ids,used) {
    const roster = globalThis.DailyBriefPeople.roster(issue,peopleHelpers);
    const links = stories.map(story => {
      const oldAnchor = story.event && !used.has(story.event) ? anchors([ids.get(story.event)]) : '';
      if (story.event) used.add(story.event);
      const note = story.summary ? `<span class="digest-note">${text(story.summary)}</span>` : '';
      return `<li>${oldAnchor}${externalLink(story.url,`<div class="headline-copy"><strong>${text(story.title)}</strong>${note}</div><span class="digest-source" title="${text(story.source)}"><span>${text(story.source)}</span> <i aria-hidden="true">↗</i></span>`,'digest-link')}</li>`;
    }).join('');
    const summary = !links && overviewSummary(issue);
    const digest = links || summary ? `<section class="edition-digest"><h2>今日重点</h2>${links ? `<ul>${links}</ul>` : `<p>${text(summary)}</p>`}</section>` : '';
    return `<div id="overview">${roster}${digest}</div>`;
  }

  function appleEpisode(url) {
    return url.hostname === 'podcasts.apple.com' && /\/podcast\/.*id\d+\/?$/.test(url.pathname) && /^\d+$/.test(url.searchParams.get('i') || '');
  }
  function youtubeEpisode(url) {
    const path = url.pathname.replace(/^\/+|\/+$/g, '');
    if (url.hostname === 'youtu.be') return /^[\w-]{11}$/.test(path);
    if (!/(^|\.)youtube(?:-nocookie)?\.com$/.test(url.hostname)) return null;
    if (path === 'watch') return /^[\w-]{11}$/.test(url.searchParams.get('v') || '');
    return path !== 'embed/videoseries' && /^(?:shorts|live|embed)\/[\w-]{11}$/.test(path);
  }
  function episodeLink(podcast,links) {
    const eligible = links.filter(row => {
      const url = new URL(row.url);
      if (/\/(?:playlist|episodes)\/?$|\.(?:xml|rss)$/i.test(url.pathname)) return false;
      if (url.hostname === 'open.spotify.com' && url.pathname.includes('/show/')) return false;
      if (youtubeEpisode(url) === false) return false;
      if (url.hostname === 'podcasts.apple.com' && !appleEpisode(url)) return false;
      return !/(?:频道首页|播放列表|节目合集|节目列表|订阅源)$/.test(string(row.text));
    });
    return eligible.find(row => podcast.episode_url && safeURL(row.url) === safeURL(podcast.episode_url)) ||
      eligible.find(row => { const url = new URL(row.url); return appleEpisode(url) || youtubeEpisode(url); }) ||
      eligible.find(row => /单集|单期|本期|同一期|episode/i.test(row.text)) ||
      eligible.find(row => /\/episodes?\/|\.(?:mp3|m4a)(?:[?#]|$)/i.test(row.url));
  }
  const episodeClock = new Intl.DateTimeFormat('zh-CN', {timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  function podcastMetadata(podcast,link) {
    const records = list(podcast.publication?.posts);
    const original = podcast.publication?.published_at || (records.find(row => link && safeURL(row.url) === safeURL(link)) || (records.length === 1 && records[0]))?.published_at;
    const time = original && /(?:Z|[+-]\d{2}:?\d{2})$/i.test(original) ? Date.parse(original) : NaN;
    const parts = [];
    if (string(podcast.series).trim()) parts.push(text(podcast.series));
    if (Number.isFinite(time)) parts.push(`<time datetime="${escape(original)}">发布于 ${episodeClock.format(time)}（北京时间）</time>`);
    return parts.length ? '<small class="podcast-meta">'+parts.join(' · ')+'</small>' : '';
  }
  function podcastMarkup(podcast,date,index = 0,fromFeed = false) {
    if (!podcast || (!fromFeed && !list(podcast.paragraphs).length)) return '';
    const links = list(podcast.links).filter(row => safeURL(row.url));
    const primary = episodeLink(podcast,links);
    const title = podcast.title_zh || podcast.title;
    const sources = distinctLinks(links,primary?.url);
    if (primary) sources.unshift(externalLink(primary.url,'打开本期节目 ↗'));
    if (assetURL(date,podcast.image?.path) && podcast.image.attribution) sources.push(`<small class="media-credit">${text(podcast.image.attribution)}</small>`);
    const intro = podcast.lead || podcast.paragraphs[0] || '来源仅提供节目信息。';
    const points = podcast.paragraphs.filter(body => body !== intro).map(body => ['',body]);
    const heading = articleHeading({title,display_title:podcast.display_title,url:primary?.url});
    return `<article class="edition-card" id="${index ? 'podcast-title-'+(index+1) : 'podcast-title'}"><div class="card-heading">${heading}${sourceMenu(sources,'更多播客来源')}</div>${cardPicture(date,podcast.image,false)}<p class="story-intro">${text(intro)}</p>${pointList(points)}${podcastMetadata(podcast,primary?.url)}</article>`;
  }

  function designCard(row,date,index) {
    const frames = [{image:row.image,source_url:row.source?.url},...list(row.gallery)];
    const paths = new Set();
    const available = frames.filter(frame => {
      const path = frame?.image?.path;
      if (paths.has(path) || !assetURL(date,path)) return false;
      paths.add(path);
      return true;
    });
    const workSource = safeURL(row.source?.url) || safeURL(row.url);
    const sources = [];
    const slides = available.map((frame,i) => {
      const href = safeURL(frame.source_url);
      if (href && href !== workSource) sources.push(`<div data-source-slide="${i}"${i ? ' hidden' : ''}>${externalLink(href,'当前图片出处 ↗')}</div>`);
      return `<figure class="gallery-slide" aria-label="图 ${i+1} / ${available.length}">${image(date,frame.image,'',null,'lazy')}</figure>`;
    });
    if (workSource) sources.push(externalLink(workSource,'作品出处 ↗'));
    const controls = slides.length > 1 ? '<small class="gallery-count">1 / '+slides.length+'</small><div class="gallery-arrows"><button type="button" data-step="-1" aria-label="上一张图片" disabled></button><button type="button" data-step="1" aria-label="下一张图片"></button></div>' : '';
    const gallery = slides.length ? `<div class="reading-gallery"><div class="gallery-track"${controls ? ' tabindex="0" role="region" aria-label="使用左右方向键切换作品图片"' : ''}>${slides.join('')}</div>${controls}</div>` : '';
    const points = list(row.observations).map(note => [note.label,note.text]);
    const intro = row.intro || (row.type ? row.title+' 是一个'+row.type+'。' : '');
    if (!points.length && row.technique && row.technique !== intro) points.push(['设计观察',row.technique]);
    return `<article id="inspiration-${index+1}" class="edition-card"><div class="card-heading">${articleHeading(row)}${sourceMenu(sources,'更多作品来源')}</div>${gallery}${intro ? `<p class="story-intro">${text(intro)}</p>` : ''}${pointList(points)}</article>`;
  }

  function newsTopic(item) {
    if (item.topic) return item.topic;
    // Earlier issues often used format labels. Only refine them when the subject is explicit.
    const headline = string(item.title);
    if (/基金.{0,12}(亏损|收益|净值)|季度财报|融资额|股票回购/.test(headline)) return '财经';
    if (/可用性测试|交互设计|无障碍设计|用户研究|落地页.{0,10}(可用性|使用阻力)|设计系统/.test(headline)) return '设计';
    const label = string(item.label);
    if (/^行业/.test(label)) return '行业';
    if (/^(技术|研究|模型|开源项目)/.test(label)) return '技术';
    if (/^(产品|功能|工具)/.test(label)) return '产品';
    if (/^(设计|财经)/.test(label)) return label.slice(0,2);
    return label;
  }
  function quickList(rows,used,ids) {
    const claimedIds = new Set([...used].map(item => item.candidate_id).filter(Boolean));
    const entries=[];
    for (const item of rows) {
      if (used.has(item) || (item.candidate_id && claimedIds.has(item.candidate_id))) continue;
      if (item.candidate_id) claimedIds.add(item.candidate_id);
      const topic = newsTopic(item);
      const intro = item.lead?.what || item.core;
      const primary = externalLink(item.url,'阅读原文 ↗');
      const other = articleLinks(item.sources,item.url);
      entries.push(`<details class="news-brief" name="news-brief" id="${ids.get(item)}"><summary>${topic ? `<span class="news-topic" data-topic="${escape(topic)}">${text(topic)}</span>` : ''}<span class="news-title" title="${text(item.title)}">${text(displayTitle(item))}</span></summary><div class="news-detail"><p>${text(intro)}</p>${safeURL(item.url) ? primary : ''}${other ? ' · '+other : ''}</div></details>`);
    }
    const more = entries.slice(6);
    return entries.slice(0,6).join('')+(more.length ? `<details id="unselected" class="more-news"><summary>更多资讯（${more.length}）</summary>${more.join('')}</details>` : '');
  }

  function overviewStats(issue) {
    const rows = ['featured','personal','quick','unselected'].flatMap(key => list(issue.product?.[key]));
    // Identity is audited editorial candidate_id, never source URLs or link counts.
    const candidates = rows.length && rows.every(row => typeof row.candidate_id === 'string' && row.candidate_id.trim()) ? new Set(rows.map(row => row.candidate_id)).size : null;
    const builders = list(issue.builders);
    const designers = [1,2].includes(issue.design_contract_version) ? list(issue.designers?.people) : [];
    const peoplePosts = [...builders.map(row => list(row.publication?.posts)), ...designers.map(row => list(row.posts))];
    const posts = peoplePosts.flat();
    const allPostsKnown = peoplePosts.length > 0 && peoplePosts.every(group => group.length && group.every(post => safeURL(post?.url)));
    const postIdentity = post => { const url = safeURL(post.url), match = url.match(/^https?:\/\/(?:www\.)?(?:x\.com|twitter\.com)\/[^/]+\/status\/(\d+)/i); return match ? 'x/status/'+match[1] : url; };
    const identity = row => {
      for (const post of list(row.publication?.posts)) {
        const match = safeURL(post.url).match(/^https?:\/\/(?:www\.)?(?:x\.com|twitter\.com)\/([^/]+)\/status\//i);
        if (match) return match[1].toLowerCase();
      }
      return string(row.author).trim().toLowerCase();
    };
    const newsletters = new Map();
    for (const source of rows.flatMap(row => list(row.sources))) {
      const href = safeURL(source.url); if(!href) continue;
      const url = new URL(href), host = url.hostname.replace(/^www\./,'').toLowerCase();
      const publisher = host === 'superhuman.ai' && url.pathname.startsWith('/p/') ? ['superhuman','Superhuman'] : host === 'therundownai.beehiiv.com' && url.pathname.startsWith('/p/') ? ['rundown','The Rundown'] : host === 'tldr.tech' && /^\/ai\/\d{4}-\d{2}-\d{2}\/?$/.test(url.pathname) ? ['tldr','TLDR AI'] : null;
      const date = string(source.text).match(/\d{4}-\d{2}-\d{2}/)?.[0];
      if(!publisher || !validDate(date)) continue;
      url.search = ''; url.hash = '';
      newsletters.set(publisher[0]+':'+url.pathname,{id:publisher[0],name:publisher[1],date,url:url.href});
    }
    return {newsletters:[...newsletters.values()],newsletterSources:new Set([...newsletters.values()].map(row => row.id)).size,candidates,authors:new Set([...builders.map(identity),...designers.map(row => string(row.handle).trim().toLowerCase())].filter(Boolean)).size,posts:allPostsKnown ? new Set(posts.map(postIdentity)).size : null,featured:list(issue.product?.featured).length};
  }

  function overviewSummary(issue) {
    if (typeof issue.overview?.summary === 'string' && issue.overview.summary.trim()) return issue.overview.summary.trim();
    // Legacy editions keep their data; reuse complete factual sentences, not an interest-count placeholder.
    const product = issue.product || {}, rows = [...list(product.quick).slice(0,1),...list(product.featured).slice(0,1)];
    if (!rows.length && !['unavailable','forbidden','none'].includes(issue.context_status?.state)) rows.push(...list(product.personal).slice(0,1));
    const sentences = rows.map(row => string(hasLead(row) ? row.lead.what : row.core).trim().match(/^.+?(?:[。！？][”」]?|$)/u)?.[0]).filter(Boolean);
    return sentences.length ? '本期资料涉及：'+[...new Set(sentences)].join('') : '';
  }
  function issueNotice(issue) {
    if (![1,2].includes(issue?.design_contract_version)) return '';
    const status = issue.designers?.status;
    if (status === 'partial') return '本期部分设计师动态未能读取。';
    if (status === 'failed') return '本期设计师动态暂时无法读取。';
    return '';
  }
  function publicationNotice(catalog, selectedDate, now = new Date()) {
    if (!catalog || selectedDate) return null;
    const dayAndTime = new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',hourCycle:'h23'}).formatToParts(now);
    const part = name => dayAndTime.find(item => item.type === name).value;
    const day = [part('year'),part('month'),part('day')].join('-');
    if (Number(part('hour')) < 8 || catalog.dates.includes(day) || catalog.latest > day) return null;
    const latest = catalog.latest ? dateParts(catalog.latest) : null;
    return {key:'unpublished:'+day,copy:'今天的简报尚未发布。'+(latest ? `目前最新是 ${latest.month} 月 ${latest.day} 日。` : '')};
  }
  function bindIssueNotice(host, message, button, focusNext) {
    const dismissed = new Set();
    let key;
    button.addEventListener('click',() => {
      if (!key) return;
      dismissed.add(key);
      host.hidden = true;
      focusNext();
    });
    return (issue, publication) => {
      const copy = publication?.copy || issueNotice(issue);
      key = publication?.key || (copy ? issue.date + ':' + issue.designers.status : '');
      host.hidden = !key || dismissed.has(key);
      message.textContent = host.hidden ? '' : copy;
    };
  }
  function renderIssue(issue) {
    if (!issue || !validDate(issue.date)) throw new Error('简报日期格式不正确。');
    if (issue.title_contract_version === 1 && !auditDisplayTitles(issue).passed) throw new Error('展示标题未通过字数或完整性校验，请修正 display_title。');
    const product = issue.product || {};
    const featured = list(product.featured), personal = list(product.personal);
    const quick = list(product.quick), more = list(product.unselected);
    const ids = new Map();
    for (const [prefix,items,offset] of [['featured-panel',featured,0],['story',personal,featured.length],['quick-item',quick,0],['unselected-item',more,0]]) {
      items.forEach((item,i) => ids.set(item,prefix+'-'+(i+offset+1)));
    }
    const used = new Set();
    const privateDataAvailable = !['unavailable','forbidden','none'].includes(issue.context_status?.state);
    const cards = interestCards(issue,featured,privateDataAvailable ? personal : [],used,ids);
    const headlines = leadStories(issue.overview,[...quick,...featured,...more,...personal.filter(row => !row.candidate_ref && privateDataAvailable)]);
    const overviewHTML = overviewMarkup(issue,headlines,ids,used);
    const people = globalThis.DailyBriefPeople.render(issue,peopleHelpers);
    const sections = [
      section('featured','兴趣线索',cards),
      people ? {id:'builders',label:'人物动态',children:[],html:people} : null,
      section('podcast','播客精选',podcastEntries(issue).map((ep,i) => podcastMarkup(ep,issue.date,i,issue.feed_content_version === 1)).join('')),
      section('design-inspiration','交互灵感',list(issue.design_inspiration).map((row,i) => designCard(row,issue.date,i)).join('')),
      section('quick','资讯速览',quickList([...quick,...featured,...more],used,ids))
    ].filter(Boolean);
    const empty = !sections.length && !headlines.length && !issue.overview?.summary;
    const articleHTML = sections.map(s => s.html).join('') || (empty ? '<section class="client-status"><p>本期暂无内容，可以切换其他已有简报的日期。</p></section>' : '');
    return {date:issue.date,empty,sections:sections.map(({html,...entry}) => entry),stats:overviewStats(issue),sourceNote:string(issue.source_note),overviewHTML,articleHTML,html:overviewHTML+articleHTML};
  }
  function directoryMarkup(sections) {
    return sections.map(section => `<div class="toc-group"><a class="toc-heading" href="#${escape(section.id)}">${text(section.label)}</a></div>`).join('');
  }
  function readingSection(elements, viewportHeight, atEnd, desktopLayout = false) {
    if (atEnd) return elements.at(-1)?.id;
    const readingLine = desktopLayout ? Math.min(160,viewportHeight/3) : Math.min(240,viewportHeight*0.22);
    const current = elements.filter(section => section.getBoundingClientRect().top <= readingLine).at(-1);
    return current?.id ?? (desktopLayout ? undefined : elements[0]?.id);
  }
  function readingProgress(scrollY,top,height,viewport,ready) {
    if (!ready || !Number.isFinite(height) || height <= viewport) return 0;
    return Math.round(Math.max(0,Math.min(1,(scrollY-top)/(height-viewport)))*100);
  }
  function normalizeCatalog(data) {
    if (!data || data.schema_version !== 1 || !Array.isArray(data.dates)) throw new Error('日期列表暂时无法读取。');
    const dates = [...new Set(data.dates.filter(validDate))].sort().reverse();
    return {dates, latest:dates.includes(data.latest) ? data.latest : dates[0] || null, issues:list(data.issues)};
  }
  const sameIssueURL = (location,currentDate,latest) => (new URLSearchParams(location.search).get('date') || latest) === currentDate;
  function createController({fetch:fetcher, location, history, onChange = () => {}}) {
    let catalog = null, currentDate = null, sequence = 0, status = null;
    const emit = state => { status = state.status; onChange({...state,catalog,currentDate}); return state; };
    async function load({refreshCatalog = false} = {}) {
      const request = ++sequence;
      emit({status:'loading'});
      try {
        if (!catalog || refreshCatalog) {
          const response = await fetcher('/api/issues', {cache:'no-cache'});
          if (!response.ok) throw new Error('暂时无法读取日期列表，请稍后重试。');
          const result = normalizeCatalog(await response.json());
          if (request !== sequence) return;
          catalog = result;
        }
        let selected = new URLSearchParams(location.search).get('date'), notice = '';
        if (selected && !validDate(selected)) {
          // Recover stale or malformed links using the verified catalog, never
          // a guessed day. Replace only the invalid parameter, without a new
          // history entry, so refresh/back cannot strand the reader again.
          const url = new URL(location.href); url.searchParams.delete('date');
          history.replaceState?.(history.state,'',url.pathname+url.search+url.hash);
          selected = null;
          notice = '日期参数无效，已显示最新可用简报。';
        }
        currentDate = selected || catalog.latest;
        if (!currentDate) return emit({status:'empty',message:'暂时还没有简报。',retry:true});
        if (!catalog.dates.includes(currentDate)) return emit({status:'missing',message:'这一天还没有简报，可以切换其他已有内容的日期。',retry:true});
        emit({status:'loading'});
        const response = await fetcher('/api/issues/'+currentDate, {cache:'no-cache'});
        if (request !== sequence) return;
        if (response.status === 404) return emit({status:'missing',message:'这一天的简报暂时不可用，可以切换其他日期。',retry:true});
        if (!response.ok) throw new Error('暂时无法读取本期简报，请稍后重试。');
        const issue = await response.json();
        if (request !== sequence) return;
        if (issue?.date !== currentDate) throw new Error('本期内容与日期不一致，请稍后重试。');
        return emit({status:'ready',issue,notice});
      } catch (error) {
        if (request === sequence) return emit({status:'error',message:error instanceof SyntaxError ? '简报数据暂时无法读取，请稍后重试。' : error.message || '网络连接暂时不可用，请稍后重试。',retry:true});
      }
    }
    async function navigate(date) {
      if (!validDate(date)) return;
      if (date === currentDate) return status === 'ready' ? undefined : load({refreshCatalog:true});
      const url = new URL(location.href); url.searchParams.set('date',date); url.hash = '';
      history.pushState({date},'',url.pathname+url.search);
      return load();
    }
    return {load,navigate,getCatalog:() => catalog,getStatus:() => status};
  }
  function bindGallery(gallery) {
    const track = gallery.querySelector('.gallery-track');
    const buttons = [...gallery.querySelectorAll('[data-step]')];
    if (!buttons.length) return () => {};
    const sources = [...gallery.closest('article').querySelectorAll('[data-source-slide]')];
    const position = () => Math.round(track.scrollLeft / (track.clientWidth || 1));
    function update() {
      const current = position();
      const focused = gallery.ownerDocument.activeElement;
      gallery.querySelector('.gallery-count').textContent = (current+1)+' / '+track.children.length;
      buttons[0].disabled = current === 0;
      buttons[1].disabled = current >= track.children.length-1;
      if (buttons.includes(focused) && focused.disabled) track.focus({preventScroll:true});
      for (const source of sources) source.hidden = Number(source.dataset.sourceSlide) !== current;
      [...track.children].forEach((slide,index) => {
        slide.inert = index !== current;
      });
    }
    function step(direction) {
      const index = Math.min(track.children.length-1,Math.max(0,position()+direction));
      const smooth = !window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      track.scrollTo({left:index*track.clientWidth,behavior:smooth ? 'smooth' : 'instant'});
    }
    function click(event) {
      if (event.target.closest('a')) return;
      const button = event.target.closest('[data-step]');
      if (button) step(Number(button.dataset.step));
      else if (track.contains(event.target) && !window.getSelection()?.toString()) {
        step(event.clientX-track.getBoundingClientRect().left < track.clientWidth/2 ? -1 : 1);
      }
    }
    function key(event) {
      if (event.target === track && ['ArrowLeft','ArrowRight'].includes(event.key)) {
        event.preventDefault(); step(event.key === 'ArrowLeft' ? -1 : 1);
      }
    }
    const observer = window.ResizeObserver ? new window.ResizeObserver(update) : null;
    observer?.observe(track);
    gallery.addEventListener('click',click);
    track.addEventListener('keydown',key);
    track.addEventListener('scroll',update,{passive:true});
    update();
    return () => {
      observer?.disconnect();
      gallery.removeEventListener('click',click);
      track.removeEventListener('keydown',key);
      track.removeEventListener('scroll',update);
    };
  }
  function mount(document, window) {
    const $ = id => document.getElementById(id), params = new URLSearchParams(window.location.search);
    let sections = [], renderedDate, archiveMonth = '', cleanupContent = () => {}, peopleBinding, contentObserver;
    const showIssueNotice = bindIssueNotice($('issue-notice'),$('issue-notice-message'),$('close-issue-notice'),() => {
      document.querySelector('.page-header .brand').focus({preventScroll:true});
      updateSection();
    });
    const imageViewer = $('designer-image-viewer'), fullImage = $('designer-image-full'), imageCaption = $('designer-image-caption');
    let imageOpener;
    function openDesignerImage(button) {
      imageOpener = button;
      const caption = button.dataset.caption;
      fullImage.alt = caption || '原始图片';
      fullImage.src = button.dataset.designerImage;
      imageCaption.textContent = caption;
      imageCaption.hidden = !caption;
      imageViewer.showModal();
    }
    $('designer-image-close').addEventListener('click',() => imageViewer.close());
    imageViewer.addEventListener('click',event => { if (event.target === imageViewer) imageViewer.close(); });
    imageViewer.addEventListener('close',() => {
      fullImage.removeAttribute('src');
      if (imageOpener?.isConnected) imageOpener.focus({preventScroll:true});
      imageOpener = undefined;
    });
    const reducedMotion = () => window.matchMedia('(prefers-reduced-motion:reduce)').matches;
    function updateProgress() {
      const main = $('issue-content'), ready = sections.length > 0 && main.getAttribute('aria-busy') !== 'true';
      const progress = $('reading-progress'); if (!progress) return;
      progress.hidden = !ready;
      const rect = main.getBoundingClientRect();
      const value = desktop.matches
        ? readingProgress(window.scrollY,0,document.documentElement.scrollHeight,window.innerHeight,ready)
        : readingProgress(window.scrollY,rect.top+window.scrollY,rect.height,window.innerHeight,ready);
      const bar = $('reading-progress-bar'); bar.setAttribute('aria-valuenow',String(value));
      $('reading-progress-fill').style.transform = `scaleX(${value/100})`;
      $('reading-progress-value').textContent = value+'%';
    }
    function updateSection() {
      updateProgress();
      const visible = sections.map(section => $(section.id)).filter(Boolean);
      const atEnd = window.scrollY > 0 && window.scrollY+window.innerHeight >= document.documentElement.scrollHeight-8;
      const active = readingSection(visible,window.innerHeight,atEnd,desktop.matches);
      for (const element of $('reading-nav').querySelectorAll('.toc-group')) element.classList.toggle('is-active',element.querySelector('.toc-heading')?.hash === '#'+active);
      for (const link of $('reading-nav').querySelectorAll('a')) {
        const selected = link.hash === '#'+active;
        link.classList.toggle('active',selected);
        if (selected) link.setAttribute('aria-current','location'); else link.removeAttribute('aria-current');
      }
    }
    function navigateAnchor(id,behavior = 'smooth') {
      const target = $(id); if (!target) return false;
      const person = /^(builder|designer)-(\d+)$/.exec(id);
      if (person) peopleBinding?.select(person[1]+'s',Number(person[2])-1,{animate:false});
      for (let detail=target.closest('details');detail;detail=detail.parentElement?.closest('details')) detail.open=true;
      (person ? $('builders') : target).scrollIntoView({block:'start',behavior:reducedMotion() ? 'instant' : behavior});
      updateSection(); return true;
    }
    let scrollFrame = 0;
    window.addEventListener('scroll',() => { if (!scrollFrame) scrollFrame = window.requestAnimationFrame(() => { scrollFrame = 0; updateSection(); }); },{passive:true});
    const desktop = window.matchMedia('(min-width: 840px)');
    desktop.addEventListener('change',() => { $('toc-container').open = desktop.matches; updateSection(); });
    window.addEventListener('resize',updateSection);
    const controller = createController({fetch:window.fetch.bind(window),location:window.location,history:window.history,onChange:drawState});
    function renderDateControls(date,catalog) {
      const dates = catalog?.dates || [], index = dates.indexOf(date), previous = index >= 0 ? dates[index+1] : null, next = index > 0 ? dates[index-1] : null;
      const picker = $('open-archive');
      const arrows = $('date-control').querySelectorAll('.date-arrow');
      for (const [button, target] of [[arrows[0], previous], [arrows[1], next]]) {
        const wasFocused = button === document.activeElement;
        button.disabled = !target;
        if (target) button.dataset.date = target;
        else delete button.dataset.date;
        if (wasFocused && !target) picker.focus({preventScroll:true});
      }
      const detail = validDate(date) ? dateParts(date) : null;
      picker.setAttribute('aria-label',detail ? '切换日期，当前为'+detail.label : '切换日期');
      picker.querySelector('b').textContent = detail ? detail.month+' 月 '+detail.day+' 日' : '选择日期';
      picker.querySelector('small').textContent = detail?.weekday || '每日 AI 简报';
    }
    function drawState(state) {
      cleanupContent(); cleanupContent = () => {};
      const main = $('issue-content'), hero = $('issue-overview-host'); main.setAttribute('aria-busy',String(state.status === 'loading'));
      $('reading-footer').hidden = state.status !== 'ready';
      renderDateControls(state.currentDate,state.catalog);
      const dateNotice = ['ready','empty'].includes(state.status)
        ? publicationNotice(state.catalog,new URLSearchParams(window.location.search).get('date')) : null;
      showIssueNotice(state.status === 'ready' ? state.issue : null,dateNotice);
      if (state.status === 'ready') {
        const view = renderIssue(state.issue); sections = view.sections;
        hero.innerHTML = view.overviewHTML; hero.hidden = !view.overviewHTML; main.innerHTML = (state.notice ? `<p class="client-notice" role="status">${escape(state.notice)}</p>` : '')+view.articleHTML; document.title = dateParts(view.date).label+' AI简报';
        $('reading-nav').innerHTML = directoryMarkup(sections);
        cleanupContent = bindContent();
        contentObserver?.disconnect(); if(window.ResizeObserver) { contentObserver = new window.ResizeObserver(updateProgress); contentObserver.observe(main); contentObserver.observe(hero); }
        if (renderedDate && renderedDate !== view.date) window.scrollTo({top:0,behavior:'instant'});
        renderedDate = view.date;
        const restoreAnchor = () => { const id = window.location.hash.slice(1); if(id) navigateAnchor(id,'instant'); updateSection(); };
        window.requestAnimationFrame(restoreAnchor);
      } else {
        hero.innerHTML = ''; hero.hidden = true; sections = []; $('reading-nav').replaceChildren(); contentObserver?.disconnect(); peopleBinding = undefined;
        const title = {loading:'正在载入简报',empty:'还没有可读的简报',missing:'没有找到这一天的简报',error:'简报暂时无法载入'}[state.status] || '简报暂时无法载入';
        main.innerHTML = `<section class="client-status" role="status"><div class="client-title"><h1>${title}</h1></div><p>${escape(state.message || '正在读取本期内容。')}</p>${state.retry ? '<button id="retry-load">重新加载</button>' : ''}</section>`;
        document.title = '每日 AI 简报';
      }
      if ($('archive-overlay').open) renderCalendar();
      updateSection();
    }
    function bindContent() {
      const main = $('issue-content');
      const root = main.querySelector('#builders');
      const roster = $('issue-overview-host').querySelector('[data-people-roster]');
      peopleBinding = root ? globalThis.DailyBriefPeople.bind(root,{roster}) : null;
      const cleanups = [...main.querySelectorAll('.reading-gallery')].map(bindGallery);
      const initial = params.get('builder');
      if (initial && /^\d+$/.test(initial)) peopleBinding?.select('builders',Number(initial),{animate:false});
      return () => {
        if (imageViewer.open) imageViewer.close();
        cleanups.forEach(stop => stop());
        peopleBinding?.cleanup();
        peopleBinding = null;
      };
    }
    function renderCalendar() {
      const catalog = controller.getCatalog(), dates = catalog?.dates || [], months = [...new Set(dates.map(date => date.slice(0,7)))].sort();
      if (!months.includes(archiveMonth)) archiveMonth = (validDate(renderedDate) && months.includes(renderedDate.slice(0,7)) ? renderedDate.slice(0,7) : months.at(-1)) || '';
      const position = months.indexOf(archiveMonth), previous = $('previous-month'), next = $('next-month');
      previous.disabled = position <= 0; next.disabled = position < 0 || position >= months.length-1;
      previous.dataset.month = months[position-1] || ''; next.dataset.month = months[position+1] || '';
      if (!archiveMonth) { $('archive-month').textContent = '暂无可用日期'; $('calendar-grid').replaceChildren(); $('calendar-note').textContent = '有简报后会在这里显示日期。'; return; }
      const [year,month] = archiveMonth.split('-').map(Number), first = (new Date(Date.UTC(year,month-1,1)).getUTCDay()+6)%7, count = new Date(Date.UTC(year,month,0)).getUTCDate(), known = new Set(dates);
      $('archive-month').textContent = `${year} 年 ${month} 月`; $('calendar-note').textContent = '高亮日期已有内容。';
      let markup = ['一','二','三','四','五','六','日'].map(day => `<span class="dow">${day}</span>`).join('')+'<span></span>'.repeat(first);
      for(let day=1;day<=count;day++) { const date = archiveMonth+'-'+String(day).padStart(2,'0'); markup += known.has(date) ? `<button${date === renderedDate ? ' class="selected" aria-current="date"' : ''} data-date="${date}" aria-label="${year}年${month}月${day}日">${day}</button>` : `<span class="calendar-unavailable" aria-label="${month}月${day}日无简报">${day}</span>`; }
      $('calendar-grid').innerHTML = markup;
    }
    const archive = $('archive-overlay');
    function openArchive() {
      archiveMonth = renderedDate?.slice(0,7) || '';
      renderCalendar();
      $('open-archive').focus({preventScroll:true});
      archive.showModal();
      ($('calendar-grid').querySelector('[aria-current="date"]') || $('close-archive')).focus();
    }
    function closeArchive() { if (archive.open) archive.close(); }
    $('close-archive').addEventListener('click',closeArchive);
    archive.addEventListener('click',event => { if (event.target === archive) closeArchive(); });
    for (const id of ['previous-month','next-month']) $(id).addEventListener('click',event => {
      const button = event.currentTarget;
      archiveMonth = button.dataset.month;
      renderCalendar();
      if (button.disabled) ($('calendar-grid').querySelector('button') || $('close-archive')).focus();
    });
    document.addEventListener('keydown',event => {
      if (event.key !== 'Escape') return;
      const menu = document.querySelector('.card-more[open]');
      if (!menu) return;
      menu.open = false;
      menu.querySelector('summary').focus({preventScroll:true});
    });
    document.addEventListener('click',event => {
      const menu = document.querySelector('.card-more[open]');
      if (menu && (!menu.contains(event.target) || event.target.closest('a'))) menu.open = false;
    });
    document.addEventListener('click',event => {
      const button = event.target.closest('button'); if(!button) return;
      if(button.id === 'open-archive') openArchive();
      else if(button.id === 'retry-load') controller.load({refreshCatalog:true});
      else if(button.dataset.designerImage) openDesignerImage(button);
      else if(button.dataset.date) { closeArchive(); controller.navigate(button.dataset.date); }
    });
    $('toc-container').open = desktop.matches;
    document.addEventListener('click',event => {
      const link = event.target.closest('#reading-nav a[href^="#"]'); if(!link) return;
      const id = link.hash.slice(1); if(!$(id)) return;
      event.preventDefault();
      if(!desktop.matches) $('toc-container').open = false;
      const url = new URL(window.location.href); url.hash = link.hash;
      window.history.replaceState(window.history.state,'',url.pathname+url.search+url.hash);
      navigateAnchor(id);
    });
    window.addEventListener('popstate',() => {
      closeArchive();
      if (controller.getStatus() === 'ready' && sameIssueURL(window.location,renderedDate,controller.getCatalog()?.latest)) { navigateAnchor(window.location.hash.slice(1),'instant'); updateSection(); }
      else controller.load();
    });
    window.addEventListener('hashchange',() => { navigateAnchor(window.location.hash.slice(1),'instant'); updateSection(); });
    controller.load().then(() => { if(params.get('state') === 'archive') openArchive(); });
    return controller;
  }
  // Exposed pure functions keep API, history, escaping and full-copy regression tests independent of a browser runtime.
  globalThis.DailyNewsClient = {escape,text,validDate,safeURL,assetURL,renderIssue,normalizeCatalog,createController,sameIssueURL,overviewStats,directoryMarkup,readingProgress,readingSection,overviewSummary,titleUnits,displayTitle,auditDisplayTitles,TITLE_LIMITS,podcastMarkup,highlightedText,issueNotice,publicationNotice,bindIssueNotice,mount};
  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded',() => mount(document,window),{once:true});
    else mount(document,window);
  }
})();
