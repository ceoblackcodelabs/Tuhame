/* Scroll and light animation for the "Browse by category" section. */
(function () {
  'use strict';
  var section = document.querySelector('.orbit');
  if (!section || !window.gsap || !window.ScrollTrigger || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  var cards = section.querySelectorAll('.orbit-card'), header = document.querySelector('.navbar');
  gsap.registerPlugin(ScrollTrigger);

  gsap.timeline({ repeat: -1, defaults: { duration: 7, ease: 'sine.inOut' } })
    .to(section, { '--light-x': '78%', '--light-y': '30%' }).to(section, { '--light-x': '74%', '--light-y': '72%' })
    .to(section, { '--light-x': '24%', '--light-y': '70%' }).to(section, { '--light-x': '28%', '--light-y': '28%' })
    .to(section, { '--light-x': '50%', '--light-y': '50%' });

  var mm = gsap.matchMedia();
  // Desktop: hold the section on screen while the cards fly out from the centre.
  mm.add('(min-width: 901px) and (min-height: 560px)', function () {
    section.classList.add('pinned');
    gsap.timeline({ scrollTrigger: {
      trigger: section, start: 'top top', end: function () { return '+=' + Math.round(innerHeight * 1.7); },
      pin: true, scrub: .7, anticipatePin: 1, invalidateOnRefresh: true,
      onToggle: function (self) { if (header) header.classList.toggle('tucked', self.isActive); }
    } }).from(cards, {
      x: function (i, el) { return section.offsetWidth / 2 - (el.offsetLeft + el.offsetWidth / 2); },
      y: function (i, el) { return section.offsetHeight / 2 - (el.offsetTop + el.offsetHeight / 2); },
      scale: .25, opacity: 0, filter: 'blur(14px)', ease: 'power3.out', stagger: .45, duration: 1.1
    }, .1).to({}, { duration: .35 });
    return function () { section.classList.remove('pinned'); if (header) header.classList.remove('tucked'); };
  });
  // Phones: each card rises in as it reaches the screen.
  mm.add('(max-width: 900px)', function () {
    cards.forEach(function (card) {
      gsap.from(card, { y: 28, opacity: 0, duration: .6, ease: 'power2.out', clearProps: 'transform,opacity',
        scrollTrigger: { trigger: card, start: 'top 94%', once: true } });
    });
  });
  addEventListener('load', function () { ScrollTrigger.refresh(); });
})();
