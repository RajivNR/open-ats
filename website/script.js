(() => {
  'use strict';
  const root = document.documentElement;
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
  const feedbackAnimations = new Set();
  function feedback(element, frames, duration = 280) {
    if (reducedMotion.matches || document.hidden || !element.animate) return;
    const animation = element.animate(frames, {duration, easing: 'cubic-bezier(.16,1,.3,1)'});
    feedbackAnimations.add(animation);
    animation.finished.then(() => feedbackAnimations.delete(animation), () => feedbackAnimations.delete(animation));
    return animation;
  }
  function stopFeedback() { feedbackAnimations.forEach(animation => animation.cancel()); }
  reducedMotion.addEventListener('change', event => { if (event.matches) stopFeedback(); });
  document.addEventListener('visibilitychange', () => { if (document.hidden) stopFeedback(); });
  const demo = document.querySelector('#experience');
  const panel = document.querySelector('#journey-panel');
  const tabs = [...document.querySelectorAll('[data-stage]')];
  const motion = document.querySelector('.motion');
  const nextButton = document.querySelector('.next-stage');
  const icon = name => `<svg class="icon" aria-hidden="true"><use href="#i-${name}"/></svg>`;
  const arrow = icon('arrow');
  const stages = [
    {
      title: 'A good first impression.',
      description: 'A simple application. A clear next step for the person on the other side.',
      status: 'Applied',
      visual: `<div class="document-row">${icon('file')}<div><strong>Alex_Kim_CV.pdf</strong><span>Product Engineer · Application received</span></div><span class="success-check">${icon('check')}</span></div>`
    },
    {
      title: 'The evidence. In context.',
      description: 'Review the application, share useful notes, and keep the person’s story together.',
      status: 'In review',
      visual: '<p class="scene-feedback">“Let’s explore Alex’s experience building accessible interfaces.”<span>Jordan · Hiring manager · Illustrative note</span></p>'
    },
    {
      title: 'A better conversation.',
      description: 'Prepare the questions, bring the panel together, and gather structured feedback.',
      status: 'Interview',
      visual: `<div class="document-row">${icon('calendar')}<div><strong>Meet the product team</strong><span>Jordan + Sam · Question kit ready</span></div><span class="success-check">${icon('check')}</span></div>`
    },
    {
      title: 'The start of something.',
      description: 'Keep approvals and offer letters connected. A thoughtful next step, all the way through.',
      status: 'Offer signed',
      visual: `<div class="scene-signature"><strong>Alex Kim</strong><span>${icon('check')}Illustrative offer signed</span></div>`
    }
  ];
  let current = 0;
  let paused = reducedMotion.matches;
  let visible = false;
  let hovered = false;
  let focused = false;
  let timer;
  let sceneAnimation;
  const announcement = document.createElement('p');
  announcement.className = 'sr-only';
  announcement.setAttribute('role', 'status');
  announcement.setAttribute('aria-live', 'polite');
  demo.append(announcement);

  function renderStage(index, manual = false) {
    current = (index + stages.length) % stages.length;
    const stage = stages[current];
    tabs.forEach((tab, i) => {
      tab.setAttribute('aria-selected', String(i === current));
      tab.tabIndex = i === current ? 0 : -1;
    });
    demo.dataset.step = String(current);
    panel.setAttribute('aria-labelledby', `stage-${current}`);
    document.getElementById('stage-title').textContent = stage.title;
    document.getElementById('stage-description').textContent = stage.description;
    document.getElementById('traveller-status').textContent = stage.status;
    document.getElementById('visual-content').innerHTML = stage.visual;
    document.getElementById('stage-count').textContent = `0${current + 1} / 04`;
    nextButton.innerHTML = `${current === 3 ? 'Replay the journey' : `Next: ${['Apply', 'Review', 'Interview', 'Offer'][current + 1]}`} ${arrow}`;
    if (manual) announcement.textContent = `${['Apply', 'Review', 'Interview', 'Offer'][current]}: ${stage.title} ${stage.description}`;
    sceneAnimation?.cancel();
    if (manual || !paused) {
      sceneAnimation = feedback(panel, [{opacity: .55, transform: 'translateY(8px)'}, {opacity: 1, transform: 'translateY(0)'}]);
    }
  }

  function schedule() {
    clearInterval(timer);
    if (!paused && visible && !hovered && !focused && !document.hidden) {
      timer = setInterval(() => renderStage(current + 1), 7000);
    }
  }

  function updateMotion() {
    root.classList.toggle('motion-paused', paused);
    motion.setAttribute('aria-pressed', String(paused));
    motion.setAttribute('aria-label', paused ? 'Play the hiring journey' : 'Pause the hiring journey');
    motion.innerHTML = `${icon(paused ? 'play' : 'pause')}<span>${paused ? 'Play tour' : 'Pause tour'}</span>`;
    if (paused) sceneAnimation?.cancel();
    schedule();
  }

  function keyboardTabs(items, callback) {
    items.forEach((item, index) => item.addEventListener('keydown', event => {
      let next;
      if (event.key === 'ArrowRight') next = (index + 1) % items.length;
      if (event.key === 'ArrowLeft') next = (index - 1 + items.length) % items.length;
      if (event.key === 'Home') next = 0;
      if (event.key === 'End') next = items.length - 1;
      if (next === undefined) return;
      event.preventDefault();
      callback(next);
      items[next].focus();
    }));
  }

  const selectStage = index => { renderStage(index, true); schedule(); };
  tabs.forEach((tab, index) => tab.addEventListener('click', () => selectStage(index)));
  keyboardTabs(tabs, selectStage);
  nextButton.addEventListener('click', () => selectStage(current + 1));
  motion.addEventListener('click', () => { paused = !paused; updateMotion(); });
  reducedMotion.addEventListener('change', event => { paused = event.matches; updateMotion(); });
  demo.addEventListener('pointerenter', event => { if (event.pointerType === 'mouse') { hovered = true; schedule(); } });
  demo.addEventListener('pointerleave', () => { hovered = false; schedule(); });
  demo.addEventListener('focusin', () => { focused = true; schedule(); });
  demo.addEventListener('focusout', event => { if (!demo.contains(event.relatedTarget)) { focused = false; schedule(); } });
  document.addEventListener('visibilitychange', schedule);
  if ('IntersectionObserver' in window) {
    new IntersectionObserver(entries => { visible = entries[0].isIntersecting; schedule(); }, { threshold: .45 }).observe(demo);
  } else { visible = true; }

  const screenTabs = [...document.querySelectorAll('[data-screen]')];
  const image = document.getElementById('product-image');
  const picture = image.closest('picture') ?? image;
  const webp = picture.querySelector('source');
  const imageSizes = '(max-width: 580px) calc(100vw - 48px), (max-width: 1100px) calc(100vw - 76px), (max-width: 1408px) calc(100vw - 128px), 1280px';
  const screenshotPanel = document.getElementById('screenshot-panel');
  const imageLink = document.getElementById('full-image');
  const inspect = document.createElement('button');
  inspect.type = 'button';
  inspect.className = 'screen-inspect';
  inspect.setAttribute('aria-pressed', 'false');
  inspect.setAttribute('aria-label', 'Zoom product screenshot');
  picture.before(inspect);
  inspect.append(picture);
  const zoomHint = document.createElement('span');
  zoomHint.className = 'zoom-hint';
  zoomHint.setAttribute('aria-hidden', 'true');
  inspect.append(zoomHint);
  let zoomed = false, screenAnimation, currentScreen = 'pipeline', imageVersion = 0, retryNumber = 0;
  const recovery = document.createElement('div');
  recovery.className = 'screen-recovery';
  recovery.hidden = true;
  recovery.setAttribute('role','status');
  const problem = document.createElement('p');
  problem.textContent = 'The screenshot could not load. Try again or use “Open full image” above.';
  const retry = document.createElement('button');
  retry.type = 'button';
  retry.className = 'screen-retry';
  retry.textContent = 'Retry screenshot';
  recovery.append(problem,retry);
  screenshotPanel.append(recovery);
  function setZoom(next) {
    zoomed = next;
    inspect.classList.toggle('is-inspecting', next);
    inspect.setAttribute('aria-pressed', String(next));
    inspect.setAttribute('aria-label', next ? 'Reset screenshot zoom' : 'Zoom product screenshot');
    const action = matchMedia('(pointer: coarse)').matches ? 'Tap' : 'Click';
    zoomHint.textContent = `${action} to ${next ? 'reset' : 'zoom'}`;
    if (!next) image.style.transformOrigin = '';
    if (webp) webp.sizes = next ? '2880px' : imageSizes;
  }
  inspect.addEventListener('click', () => { setZoom(!zoomed); loadScreen(currentScreen); });
  inspect.addEventListener('keydown', event => { if (event.key === 'Escape') setZoom(false); });
  inspect.addEventListener('pointermove', event => {
    if (!zoomed || event.pointerType !== 'mouse' || reducedMotion.matches) return;
    const bounds = inspect.getBoundingClientRect();
    image.style.transformOrigin = `${(event.clientX - bounds.left) / bounds.width * 100}% ${(event.clientY - bounds.top) / bounds.height * 100}%`;
  });
  setZoom(false);
  const screens = {
    pipeline: { name: 'Hiring pipeline', image: '/assets/pipeline.png?v=90be9887', variants: ['/assets/pipeline-720-ec2c41f0.webp 720w','/assets/pipeline-1440-b7508864.webp 1440w','/assets/pipeline-2880-7d18edd6.webp 2880w'], alt: 'Current openATS hiring pipeline with the warm sidebar, green stage controls and fictional candidates grouped by stage.', caption: 'The openATS hiring pipeline. Real product, synthetic demo data.' },
    workspace: { name: 'Daily workspace', image: '/assets/workspace.png?v=e680cd12', variants: ['/assets/workspace-720-7a97059a.webp 720w','/assets/workspace-1440-f4b1ebcc.webp 1440w','/assets/workspace-2880-fab6cdae.webp 2880w'], alt: 'Current openATS recruiter workspace with the warm sidebar, daily hiring activity, review queue and synthetic demo data.', caption: 'The openATS daily workspace. Real product, synthetic demo data.' }
  };
  function loadScreen(key, animate = false, retrying = false) {
    currentScreen = key;
    const screen = screens[key], version = ++imageVersion;
    const restoreFocus = retrying && document.activeElement === retry;
    const nonce = retrying ? ++retryNumber : 0;
    const versionUrl = url => nonce ? `${url}${url.includes('?') ? '&' : '?'}retry=${nonce}` : url;
    screenshotPanel.setAttribute('aria-busy','true');
    screenshotPanel.dataset.imageState = 'loading';
    inspect.disabled = false;
    if (retrying) { retry.disabled = true; retry.textContent = 'Retrying…'; }
    else { recovery.hidden = true; screenshotPanel.classList.remove('image-failed'); }
    image.alt = screen.alt;
    imageLink.href = screen.image;
    document.getElementById('screen-caption').textContent = screen.caption;
    if (webp) webp.srcset = screen.variants.map(variant => {
      const [url,width] = variant.split(' ');
      return `${versionUrl(url)} ${width}`;
    }).join(', ');
    image.src = versionUrl(screen.image);
    function decodeSelected(allowFallback) {
      image.decode().then(() => {
        if (version !== imageVersion) return;
        screenshotPanel.setAttribute('aria-busy','false');
        screenshotPanel.dataset.imageState = 'ready';
        screenshotPanel.classList.remove('image-failed');
        inspect.disabled = false;
        if (restoreFocus) inspect.focus({preventScroll:true});
        recovery.hidden = true;
        retry.disabled = false;
        retry.textContent = 'Retry screenshot';
        if (animate) screenAnimation = feedback(screenshotPanel, [{opacity:.65},{opacity:1}], 240);
      }).catch(() => {
        if (version !== imageVersion) return;
        if (allowFallback && webp?.hasAttribute('srcset')) {
          webp.removeAttribute('srcset');
          image.src = versionUrl(screen.image);
          decodeSelected(false);
          return;
        }
        screenshotPanel.setAttribute('aria-busy','false');
        screenshotPanel.dataset.imageState = 'error';
        screenshotPanel.classList.add('image-failed');
        inspect.disabled = true;
        recovery.hidden = false;
        retry.disabled = false;
        retry.textContent = 'Retry screenshot';
      });
    }
    decodeSelected(true);
  }
  function showScreen(index) {
    const selected = screenTabs[index];
    if (selected.getAttribute('aria-selected') === 'true') return;
    setZoom(false);
    screenAnimation?.cancel();
    screenTabs.forEach(tab => { tab.setAttribute('aria-selected', String(tab === selected)); tab.tabIndex = tab === selected ? 0 : -1; });
    const key = selected.dataset.screen;
    document.querySelector('.browser-bar > span:nth-child(2)').textContent = `openATS / ${screens[key].name}`;
    screenshotPanel.setAttribute('aria-labelledby', selected.id);
    loadScreen(key,true);
  }
  screenTabs.forEach((tab, index) => tab.addEventListener('click', () => showScreen(index)));
  keyboardTabs(screenTabs, showScreen);
  retry.addEventListener('click', () => loadScreen(currentScreen,false,true));
  loadScreen('pipeline');

  const header = document.querySelector('.header');
  const menu = document.querySelector('.menu-toggle');
  function setMenu(open, restoreFocus = false) {
    header.classList.toggle('nav-open', open);
    menu.setAttribute('aria-expanded', String(open));
    menu.setAttribute('aria-label', open ? 'Close navigation' : 'Open navigation');
    menu.innerHTML = icon(open ? 'close' : 'menu');
    if (open) feedback(document.getElementById('navigation'), [{opacity: .5, transform: 'translateY(-6px)'}, {opacity: 1, transform: 'translateY(0)'}], 220);
    if (restoreFocus) menu.focus();
  }
  menu.addEventListener('click', () => setMenu(menu.getAttribute('aria-expanded') !== 'true'));
  document.querySelectorAll('#navigation a').forEach(link => link.addEventListener('click', () => setMenu(false)));
  header.addEventListener('keydown', event => {
    if (event.key === 'Escape' && menu.getAttribute('aria-expanded') === 'true') setMenu(false, true);
  });
  // Match navigation emphasis to the section being read, without a scroll loop.
  const navigationLinks = [...document.querySelectorAll('#navigation a[href^="#"]')];
  if ('IntersectionObserver' in window) {
    const visibleSections = new Set();
    // Reuse one observer for all destinations.
    const sectionObserver = new IntersectionObserver(entries => {
      entries.forEach(entry => entry.isIntersecting ? visibleSections.add(entry.target) : visibleSections.delete(entry.target));
      const currentSection = [...visibleSections].sort((a,b) => Math.abs(a.getBoundingClientRect().top) - Math.abs(b.getBoundingClientRect().top))[0];
      navigationLinks.forEach(link => {
        if (currentSection && link.hash === `#${currentSection.id}`) link.setAttribute('aria-current','location');
        else link.removeAttribute('aria-current');
      });
    }, {rootMargin: '-12% 0px -45% 0px'});
    navigationLinks.forEach(link => sectionObserver.observe(document.querySelector(link.hash)));
  }
  if ('ResizeObserver' in window) new ResizeObserver(() => {
    root.style.setProperty('--header-offset',`${Math.ceil(header.getBoundingClientRect().height) + 16}px`);
  }).observe(header);
  // Native disclosures retain their semantics and work without JavaScript.
  document.querySelectorAll('.faq-list details').forEach(details => {
    const summary = details.querySelector('summary');
    let expanded = details.open, animation;
    details.addEventListener('toggle', () => { if (!animation) expanded = details.open; });
    function finish() {
      animation?.cancel();
      animation = undefined;
      details.open = expanded;
      details.style.overflow = '';
    }
    details.addEventListener('open-details', () => { expanded = true; finish(); });
    summary.addEventListener('click', event => {
      event.preventDefault();
      const from = details.getBoundingClientRect().height;
      expanded = !expanded;
      animation?.cancel();
      animation = undefined;
      if (reducedMotion.matches || !details.animate) { details.open = expanded; return; }
      details.open = true;
      const to = expanded ? details.getBoundingClientRect().height : summary.getBoundingClientRect().height + 1;
      details.style.overflow = 'hidden';
      const next = details.animate([{height: `${from}px`}, {height: `${to}px`}], {duration: 300, easing: 'cubic-bezier(.16,1,.3,1)'});
      animation = next;
      next.finished.then(() => { if (animation === next) finish(); }, () => {});
    });
    reducedMotion.addEventListener('change', event => { if (event.matches) finish(); });
    document.addEventListener('visibilitychange', () => { if (document.hidden) finish(); });
  });
  const answers = [...document.querySelectorAll('.faq-list details[id]')];
  answers.forEach(details => document.querySelectorAll(`a[href="#${details.id}"]`).forEach(link => link.addEventListener('click', event => {
    event.preventDefault();
    details.dispatchEvent(new Event('open-details'));
    if (location.hash !== `#${details.id}`) history.pushState(null,'',`#${details.id}`);
    details.querySelector('summary').focus({preventScroll:true});
    details.scrollIntoView({block:'start',behavior:reducedMotion.matches ? 'instant' : 'smooth'});
  })));
  const linked = answers.find(details => `#${details.id}` === location.hash);
  if (linked) linked.open = true;
  document.querySelectorAll('[data-journey-stage]').forEach(link => link.addEventListener('click', () => {
    paused = true;
    updateMotion();
    selectStage(Number(link.dataset.journeyStage));
  }));
  root.classList.add('js');
  updateMotion();
})();
