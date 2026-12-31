/* The countdown to the New Year as a card for any dashboard (docs/adr/046): type: custom:curtain-studio-countdown
 *
 * It shows the clock that the countdown counts by. Whoever compares it with the clock on the television sees whether the two agree, and sets it with a tap when the television
 * reaches a whole minute, or by a second. `lights` in its settings: other lights that get dimmer with the countdown and go out for the show. */

const WORDS = {
  en: {
    title: 'New Year countdown', clock: 'Clock of the countdown', left: 'to midnight', on: 'On', off: 'Off', tap: 'The TV shows a whole minute: now!', tapped: 'Set to the TV',
    by_itself: 'Switch on by itself at 23:55', always: (name) => `${name}: countdown all the time`, half_hours: 'Show for 20 s every half hour', tests: 'Tests', soon: (s) => `It starts in ${s} s, in time with the ticking.`, stop: 'Stop the test', making: 'Getting ready…',
    test: { visit: 'Show for 20 s', minute: 'Last minute', ten: 'Last 10 seconds', midnight: 'Midnight', fireworks: 'Fireworks' },
    phases: {
      off: 'The curtain shows the music or the TV.', waiting: 'It starts on December 31.', counting: 'The curtain counts. Music and TV go on.', final: 'The show has all lights.', dark: 'Everything is dark.', midnight: 'Happy New Year!',
      fireworks: 'Fireworks',
    },
    ticks: 'Ticking', speaker: 'Speaker', choose: 'Choose a speaker', volumes: { evening: 'During the evening', minute: 'Last 5 minutes', last: 'Last 30 seconds' }, volume: 'Volume', earlier: 'Ticks 0.1 s earlier', later: 'Ticks 0.1 s later',
    sound: { off: '', starting: 'The speaker is starting…', ready: 'Ready. You hear it when the countdown shows.', loud: 'Ticking', busy: 'This speaker is playing something else. The ticking starts when that ends or is paused.', problem: '' },
    late: (s) => (s === 0 ? 'Same time as Home Assistant' : `The TV is ${Math.abs(s)} s ${s > 0 ? 'late' : 'early'}`),
  },
  pl: {
    title: 'Odliczanie do północy', clock: 'Zegar odliczania', left: 'do północy', on: 'Włączone', off: 'Wyłączone', tap: 'W telewizji pełna minuta: teraz!', tapped: 'Ustawione według telewizji',
    by_itself: 'Włącz samo o 23:55', always: (name) => `${name}: odliczanie cały czas`, half_hours: 'Pokaż na 20 s co pół godziny', tests: 'Testy', soon: (s) => `Zaczyna się za ${s} s, w rytm tykania.`, stop: 'Zakończ test', making: 'Przygotowuję…',
    test: { visit: 'Wejście na 20 s', minute: 'Ostatnia minuta', ten: 'Ostatnie 10 s', midnight: 'Północ', fireworks: 'Fajerwerki' },
    phases: {
      off: 'Na kurtynie jest muzyka albo telewizor.', waiting: 'Zacznie się 31 grudnia.', counting: 'Kurtyna odlicza. Muzyka i telewizor grają dalej.', final: 'Pokaz ma wszystkie światła.', dark: 'Ciemność',
      midnight: 'Szczęśliwego Nowego Roku!', fireworks: 'Fajerwerki',
    },
    ticks: 'Tykanie', speaker: 'Głośnik', choose: 'Wybierz głośnik', volumes: { evening: 'Wejścia w ciągu wieczoru', minute: 'Ostatnie 5 minut', last: 'Ostatnie 30 sekund' }, volume: 'Głośność', earlier: 'Tik 0,1 s wcześniej', later: 'Tik 0,1 s później',
    sound: { off: '', starting: 'Głośnik się uruchamia…', ready: 'Gotowe. Usłyszysz je razem z odliczaniem.', loud: 'Tyka', busy: 'Na tym głośniku gra coś innego. Tykanie ruszy, gdy to się skończy lub stanie na pauzie.', problem: '' },
    late: (s) => (s === 0 ? 'Ten sam czas co w Home Assistancie' : `Telewizor ${s > 0 ? 'spóźnia się' : 'spieszy się'} o ${String(Math.abs(s)).replace('.', ',')} s`),
  },
};

const STYLE = `
  ha-card { padding: 16px; display: flex; flex-direction: column; gap: 14px; }
  .top { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
  h2 { margin: 0; font-size: 18px; font-weight: 500; }
  .phase { color: var(--secondary-text-color); font-size: 14px; }
  .clock { text-align: center; }
  .time { font-size: clamp(44px, 14vw, 64px); line-height: 1.05; font-weight: 600; font-variant-numeric: tabular-nums; letter-spacing: -0.5px; }
  .left { font-size: 18px; font-variant-numeric: tabular-nums; }
  .small { color: var(--secondary-text-color); font-size: 13px; }
  button { font: inherit; color: var(--primary-text-color); background: var(--secondary-background-color); border: 0; border-radius: 12px; min-height: 48px; padding: 8px 12px; cursor: pointer; touch-action: manipulation; }
  button:active { filter: brightness(0.85); }
  button:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
  button[disabled] { opacity: 0.5; cursor: default; }
  .tap { background: var(--primary-color); color: var(--text-primary-color, #fff); font-weight: 500; min-height: 56px; }
  .checks { display: flex; flex-direction: column; }
  .moves { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }
  .switch { min-height: 44px; min-width: 124px; border-radius: 22px; }
  .switch[aria-checked="true"] { background: var(--state-active-color, #f5a623); color: #1b1200; font-weight: 600; }
  .row { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
  label { display: flex; align-items: center; gap: 10px; min-height: 44px; }
  input { width: 22px; height: 22px; accent-color: var(--primary-color); }
  h3 { margin: 6px 0 0; font-size: 15px; font-weight: 500; }
  .tests { display: grid; grid-template-columns: repeat(2, 1fr); gap: 8px; }
  .ticks { display: flex; flex-direction: column; gap: 10px; }
  .pair { display: grid; grid-template-columns: repeat(2, 1fr); gap: 8px; }
  select { font: inherit; color: var(--primary-text-color); background: var(--secondary-background-color); border: 0; border-radius: 12px; min-height: 48px; padding: 0 12px; width: 100%; }
  input[type="range"] { width: 100%; height: 44px; margin: 0; }
  .loud { display: grid; grid-template-columns: 1fr auto; align-items: center; column-gap: 12px; }
  .loud input { grid-column: 1 / -1; height: 36px; }
  [hidden] { display: none !important; }
  .problem { color: var(--error-color); font-size: 14px; }
`;

const two = (n) => String(n).padStart(2, '0');

/** A number of seconds as hours, minutes and seconds. */
export const spell = (seconds) => {
  const s = Math.max(0, Math.ceil(seconds - 0.001));
  return s >= 3600 ? `${Math.floor(s / 3600)}:${two(Math.floor(s / 60) % 60)}:${two(s % 60)}` : `${Math.floor(s / 60)}:${two(s % 60)}`;
};

class CurtainStudioCountdown extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this._ahead = 0; // Home Assistant's clock minus ours, in seconds
    this._now = null; // its last answer
    this._came = 0; // and when that was, by our clock
    this._busy = false;
  }

  setConfig(config) {
    this._config = config;
  }

  getCardSize() {
    return 6;
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._words) {
      this._words = WORDS[(hass.language || 'en').split('-')[0]] || WORDS.en;
      this._draw();
    }
    if (this.isConnected && !this._stop) this._follow();
  }

  connectedCallback() {
    this._ticks = setInterval(() => this._tick(), 100);
    if (this._hass && !this._stop) this._follow();
  }

  disconnectedCallback() {
    clearInterval(this._ticks);
    const stop = this._stop;
    this._stop = null;
    if (stop) stop.then((done) => done()).catch(() => {});
  }

  /** Compare the two clocks, with the quickest of a few answers, and hear of every change. */
  async _follow() {
    this._stop = this._hass.connection.subscribeMessage((news) => this._take(news), { type: 'curtain_studio/countdown/subscribe' });
    this._stop.catch((err) => this._fail(err));
    const lights = this._config && this._config.lights; // other lights that get dimmer with it, named in the card's settings
    this._stop.then(() => lights && this._now && JSON.stringify(lights) !== JSON.stringify(this._now.lights) && this._set({ lights })).catch(() => {});
    let best = Infinity;
    for (let n = 0; n < 5; n += 1) {
      try {
        const asked = Date.now();
        const said = await this._hass.callWS({ type: 'curtain_studio/countdown' });
        const took = Date.now() - asked;
        if (took < best) {
          best = took;
          this._ahead = said.now - (asked + took / 2) / 1000;
        }
      } catch (err) {
        this._fail(err);
        return;
      }
    }
  }

  _take(news) {
    this._now = news;
    this._came = Date.now() / 1000;
    this._show();
  }

  _fail(err) {
    this._problem = err.message || String(err);
    this._show();
  }

  async _ask(message) {
    this._problem = '';
    try {
      this._take(await this._hass.callWS(message));
    } catch (err) {
      this._fail(err);
    }
  }

  _set(what) {
    return this._ask({ type: 'curtain_studio/countdown/set', ...what });
  }

  _draw() {
    const w = this._words;
    this.shadowRoot.innerHTML = `<style>${STYLE}</style><ha-card>
      <div class="top"><h2></h2><button class="switch" role="switch"></button></div>
      <div class="phase" aria-live="polite"></div>
      <div class="clock"><div class="small name"></div><div class="time">–</div><div class="left"></div><div class="small late"></div></div>
      <button class="tap"></button>
      <div class="moves">${[-1, -0.2, 0.2, 1].map((s) => `<button data-move="${s}">${s > 0 ? '+' : '−'}${String(Math.abs(s)).replace('.', w === WORDS.pl ? ',' : '.')} s</button>`).join('')}</div>
      <div class="checks"><label><input type="checkbox" data-set="half_hours"><span>${w.half_hours}</span></label><label><input type="checkbox" data-set="by_itself"><span>${w.by_itself}</span></label></div><div class="checks curtains"></div>
      <div class="ticks"><div class="top"><h3>${w.ticks}</h3><button class="switch sound" role="switch" aria-label="${w.ticks}"></button></div>
        <select aria-label="${w.speaker}"></select>
        ${Object.entries(w.volumes).map(([stage, name]) => `<div class="loud"><span class="small">${name}</span><span class="small percent" data-percent="${stage}"></span><input type="range" min="0" max="100" step="1" data-volume="${stage}" aria-label="${w.volume}: ${name}"></div>`).join('')}
        <div class="pair"><button data-tick="-0.1">${w.earlier}</button><button data-tick="0.1">${w.later}</button></div>
        <div class="small state" aria-live="polite"></div></div>
      <h3>${w.tests}</h3>
      <div class="tests">${Object.entries(w.test).map(([what, name]) => `<button data-test="${what}">${name}</button>`).join('')}</div>
      <button class="stop" hidden>${w.stop}</button>
      <div class="problem" role="alert"></div></ha-card>`;
    const $ = (q) => this.shadowRoot.querySelector(q);
    this._$ = $;
    $('h2').textContent = w.title;
    $('.name').textContent = w.clock;
    $('.tap').textContent = w.tap;
    $('.switch').setAttribute('aria-label', w.title);
    $('.switch').addEventListener('click', () => this._now && this._set({ on: !this._now.on }));
    // The moment of the touch counts, not the one when the finger leaves.
    $('.tap').addEventListener('pointerdown', () => this._tapped());
    $('.tap').addEventListener('keydown', (e) => (e.key === 'Enter' || e.key === ' ') && !e.repeat && this._tapped());
    for (const b of this.shadowRoot.querySelectorAll('[data-move]')) b.addEventListener('click', () => this._set({ move: -Number(b.dataset.move) })); // a clock that is ahead means a television that is less late
    for (const box of this.shadowRoot.querySelectorAll('[data-set]')) box.addEventListener('change', () => this._set({ [box.dataset.set]: box.checked }));
    const ticks = (what) => this._ask({ type: 'curtain_studio/countdown/ticks', ...what });
    $('.sound').addEventListener('click', () => this._now && ticks({ on: !this._now.ticks.on }));
    $('select').addEventListener('change', (e) => e.target.value && ticks({ media_player: e.target.value }));
    for (const slider of this.shadowRoot.querySelectorAll('[data-volume]')) {
      slider.addEventListener('input', () => ($(`[data-percent=${slider.dataset.volume}]`).textContent = `${slider.value} %`));
      slider.addEventListener('change', () => ticks({ volumes: { [slider.dataset.volume]: Number(slider.value) } }));
    }
    for (const b of this.shadowRoot.querySelectorAll('[data-tick]')) b.addEventListener('click', () => ticks({ move: Number(b.dataset.tick) }));
    for (const b of this.shadowRoot.querySelectorAll('[data-test]')) {
      b.addEventListener('click', async () => {
        const name = b.textContent;
        this._busy = true;
        b.textContent = w.making;
        this._show();
        await this._ask({ type: 'curtain_studio/countdown/test', what: b.dataset.test });
        this._busy = false;
        b.textContent = name;
        this._show();
      });
    }
    $('.stop').addEventListener('click', () => this._ask({ type: 'curtain_studio/countdown/test' }));
    this._show();
  }

  async _tapped() {
    const at = Date.now() / 1000 + this._ahead;
    await this._set({ minute_at: at });
    if (this._problem) return;
    this._$('.tap').textContent = this._words.tapped;
    clearTimeout(this._told);
    this._told = setTimeout(() => (this._$('.tap').textContent = this._words.tap), 2500);
  }

  _show() {
    const now = this._now, w = this._words, $ = this._$;
    if (!$) return;
    $('.problem').textContent = this._problem || (now && now.problem) || '';
    if (!now) return;
    $('.switch').textContent = now.on ? w.on : w.off;
    $('.switch').setAttribute('aria-checked', String(now.on));
    $('.late').textContent = w.late(Math.round(now.late * 10) / 10);
    for (const box of this.shadowRoot.querySelectorAll('[data-set]')) box.checked = now[box.dataset.set];
    for (const b of this.shadowRoot.querySelectorAll('[data-test]')) b.disabled = this._busy;
    $('.stop').hidden = !now.test;
    $('.sound').textContent = now.ticks.on ? w.on : w.off;
    $('.sound').setAttribute('aria-checked', String(now.ticks.on));
    const names = JSON.stringify(now.curtains);
    if (names !== this._curtains) {
      this._curtains = names;
      $('.curtains').replaceChildren(...now.curtains.map(({ address, name, always }) => {
        const line = document.createElement('label'), box = document.createElement('input'), text = document.createElement('span');
        box.type = 'checkbox';
        box.checked = always;
        text.textContent = w.always(name);
        box.addEventListener('change', () => this._set({ always: this._now.curtains.filter((c) => (c.address === address ? box.checked : c.always)).map((c) => c.address) }));
        line.append(box, text);
        return line;
      }));
    }
    const speakers = JSON.stringify([now.ticks.players, now.ticks.player]);
    if (speakers !== this._speakers) {
      this._speakers = speakers;
      $('select').replaceChildren(...[{ id: '', name: w.choose }, ...now.ticks.players].map(({ id, name }) => new Option(name, id, false, id === (now.ticks.player || ''))));
    }
    for (const slider of this.shadowRoot.querySelectorAll('[data-volume]')) {
      if (this.shadowRoot.activeElement === slider) continue; // somebody is moving it
      slider.value = now.ticks.volumes[slider.dataset.volume];
      $(`[data-percent=${slider.dataset.volume}]`).textContent = `${slider.value} %`;
    }
    $('.state').textContent = now.ticks.problem || w.sound[now.ticks.state];
    this._tick();
  }

  _tick() {
    const now = this._now, $ = this._$;
    if (!now || !$) return;
    const server = Date.now() / 1000 + this._ahead;
    const soon = Math.ceil(now.test_in - (Date.now() / 1000 - this._came));
    const phase = (now.test ? `Test: ${this._words.test[now.test]}. ` : '') + (now.test && soon > 0 ? this._words.soon(soon) : this._words.phases[now.phase]);
    if ($('.phase').textContent !== phase) $('.phase').textContent = phase;
    const left = now.test && now.test_in === 0 ? now.left - (Date.now() / 1000 - this._came) : now.midnight + now.late - server;
    const time = new Date((server - now.late) * 1000).toLocaleTimeString('en-GB', { hour12: false, timeZone: this._hass.config.time_zone });
    if ($('.time').textContent !== time) $('.time').textContent = time;
    const said = left > 0 ? `${spell(left)} ${this._words.left}` : this._words.phases[left > -60 ? 'midnight' : 'fireworks'];
    if ($('.left').textContent !== said) $('.left').textContent = said;
  }
}

if (!customElements.get('curtain-studio-countdown')) customElements.define('curtain-studio-countdown', CurtainStudioCountdown);
window.customCards = window.customCards || [];
if (!window.customCards.some((card) => card.type === 'curtain-studio-countdown')) {
  window.customCards.push({ type: 'curtain-studio-countdown', name: 'Curtain Studio: New Year countdown', description: 'Switch the countdown on the curtain on and off, and set its clock to the TV.' });
}
