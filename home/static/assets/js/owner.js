/* Lister public page: the hero carousel. */
(function () {
  'use strict';
  const slides = [...document.querySelectorAll('.o-slide')];
  if (slides.length < 2) return;
  const dots = document.querySelector('.o-dots');
  const still = matchMedia('(prefers-reduced-motion:reduce)').matches;
  let i = 0, timer;
  const go = n => {
    slides[i].classList.remove('on');
    dots.children[i].classList.remove('on');
    i = (n + slides.length) % slides.length;
    slides[i].classList.add('on');
    dots.children[i].classList.add('on');
    clearInterval(timer);
    if (!still) timer = setInterval(() => go(i + 1), 7000);
  };
  slides.forEach((_, n) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.setAttribute('aria-label', 'Slide ' + (n + 1));
    b.onclick = () => go(n);
    dots.appendChild(b);
  });
  document.querySelector('.o-arrow.prev').onclick = () => go(i - 1);
  document.querySelector('.o-arrow.next').onclick = () => go(i + 1);
  go(0);
})();
