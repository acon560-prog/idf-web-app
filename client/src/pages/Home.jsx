import React from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import Pricing from "../components/Pricing";
import { SHOW_PRICING } from "../config/accessMode.js";
import rainHero from "../assets/rain-hero.jpg";

const PHONE_DISPLAY = "438-824-7573";
const PHONE_HREF = "tel:+14388247573";

const Home = () => {
  const { t } = useTranslation();

  const proofItems = t("home.proof.items", { returnObjects: true });
  const serviceItems = t("home.services.items", { returnObjects: true });
  const experienceItems = t("home.experience.items", { returnObjects: true });
  const processSteps = t("home.process.steps", { returnObjects: true });
  const whyItems = t("home.why.items", { returnObjects: true });

  return (
    <>
      {/* Hero — full-bleed, brand first */}
      <section className="relative min-h-[88vh] overflow-hidden text-white">
        <img
          src={rainHero}
          alt=""
          className="absolute inset-0 h-full w-full object-cover"
        />
        <div className="absolute inset-0 bg-gradient-to-r from-slate-950/85 via-slate-900/70 to-slate-900/40" />
        <div className="relative mx-auto flex min-h-[88vh] max-w-6xl flex-col justify-end px-4 pb-20 pt-28 md:justify-center md:px-8 md:pb-24">
          <p className="text-sm font-semibold uppercase tracking-[0.28em] text-sky-200/90">
            CiviSpec
          </p>
          <h1 className="mt-4 max-w-3xl text-4xl font-bold leading-tight tracking-tight sm:text-5xl lg:text-6xl">
            {t("home.hero.title")}
          </h1>
          <p className="mt-5 max-w-2xl text-lg text-slate-200/95 sm:text-xl">
            {t("home.hero.subtitle")}
          </p>
          <div className="mt-8 flex flex-col gap-3 sm:flex-row sm:items-center">
            <Link
              to="/contact"
              className="inline-flex items-center justify-center rounded-md bg-sky-500 px-7 py-3 text-sm font-semibold text-white transition hover:bg-sky-400 focus:outline-none focus:ring-2 focus:ring-sky-300 focus:ring-offset-2 focus:ring-offset-slate-900"
            >
              {t("home.hero.cta.primary")}
            </Link>
            <a
              href="#services"
              className="inline-flex items-center justify-center rounded-md border border-white/40 px-7 py-3 text-sm font-semibold text-white transition hover:border-white hover:bg-white/10 focus:outline-none focus:ring-2 focus:ring-white/60 focus:ring-offset-2 focus:ring-offset-slate-900"
            >
              {t("home.hero.cta.secondary")}
            </a>
          </div>
          <p className="mt-8 text-sm text-slate-300">
            {t("home.hero.license")}
            {" · "}
            <a href={PHONE_HREF} className="underline-offset-2 hover:underline">
              {PHONE_DISPLAY}
            </a>
          </p>
        </div>
      </section>

      {/* Proof strip */}
      <section className="border-b border-slate-200 bg-slate-50">
        <div className="mx-auto grid max-w-6xl gap-4 px-4 py-8 sm:grid-cols-2 md:grid-cols-3 md:px-8 lg:grid-cols-5">
          {(Array.isArray(proofItems) ? proofItems : []).map((item) => (
            <p
              key={item}
              className="text-sm font-medium leading-snug text-slate-700"
            >
              {item}
            </p>
          ))}
        </div>
      </section>

      {/* Services */}
      <section id="services" className="scroll-mt-24 bg-white py-20 md:py-24">
        <div className="mx-auto max-w-6xl px-4 md:px-8">
          <h2 className="text-3xl font-bold tracking-tight text-slate-900 sm:text-4xl">
            {t("home.services.title")}
          </h2>
          <p className="mt-4 max-w-2xl text-lg text-slate-600">
            {t("home.services.subtitle")}
          </p>
          <div className="mt-12 grid gap-10 md:grid-cols-2">
            {(Array.isArray(serviceItems) ? serviceItems : []).map((item, index) => (
              <div key={item.title} className="border-t border-slate-200 pt-6">
                <p className="text-xs font-semibold uppercase tracking-widest text-sky-700">
                  {String(index + 1).padStart(2, "0")}
                </p>
                <h3 className="mt-2 text-xl font-semibold text-slate-900">
                  {item.title}
                </h3>
                <p className="mt-3 text-slate-600">{item.description}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* Experience */}
      <section id="experience" className="scroll-mt-24 bg-slate-50 py-20 md:py-24">
        <div className="mx-auto max-w-6xl px-4 md:px-8">
          <h2 className="text-3xl font-bold tracking-tight text-slate-900 sm:text-4xl">
            {t("home.experience.title")}
          </h2>
          <p className="mt-4 max-w-2xl text-lg text-slate-600">
            {t("home.experience.subtitle")}
          </p>
          <ul className="mt-10 max-w-3xl space-y-4">
            {(Array.isArray(experienceItems) ? experienceItems : []).map((item) => (
              <li
                key={item}
                className="flex gap-3 text-base leading-relaxed text-slate-700"
              >
                <span className="mt-2 h-1.5 w-1.5 flex-shrink-0 rounded-full bg-sky-600" />
                <span>{item}</span>
              </li>
            ))}
          </ul>
        </div>
      </section>

      {/* Process */}
      <section className="bg-white py-20 md:py-24">
        <div className="mx-auto max-w-6xl px-4 md:px-8">
          <h2 className="text-3xl font-bold tracking-tight text-slate-900 sm:text-4xl">
            {t("home.process.title")}
          </h2>
          <ol className="mt-12 grid gap-8 sm:grid-cols-2 lg:grid-cols-4">
            {(Array.isArray(processSteps) ? processSteps : []).map((step, index) => (
              <li key={step.title}>
                <p className="text-sm font-semibold text-sky-700">
                  {String(index + 1).padStart(2, "0")}
                </p>
                <h3 className="mt-2 text-lg font-semibold text-slate-900">
                  {step.title}
                </h3>
                <p className="mt-2 text-sm text-slate-600">{step.description}</p>
              </li>
            ))}
          </ol>
        </div>
      </section>

      {/* Why + credentials */}
      <section id="about" className="scroll-mt-24 bg-slate-900 py-20 text-white md:py-24">
        <div className="mx-auto grid max-w-6xl gap-12 px-4 md:grid-cols-2 md:px-8">
          <div>
            <h2 className="text-3xl font-bold tracking-tight sm:text-4xl">
              {t("home.why.title")}
            </h2>
            <p className="mt-4 text-slate-300">{t("home.why.subtitle")}</p>
            <ul className="mt-8 space-y-3">
              {(Array.isArray(whyItems) ? whyItems : []).map((item) => (
                <li key={item} className="flex gap-3 text-slate-200">
                  <span className="mt-2 h-1.5 w-1.5 flex-shrink-0 rounded-full bg-sky-400" />
                  <span>{item}</span>
                </li>
              ))}
            </ul>
          </div>
          <div>
            <h2 className="text-3xl font-bold tracking-tight sm:text-4xl">
              {t("home.credentials.title")}
            </h2>
            <p className="mt-4 text-slate-300">{t("home.credentials.blurb")}</p>
            <dl className="mt-8 space-y-4 text-sm">
              <div>
                <dt className="font-semibold text-sky-300">
                  {t("home.credentials.engineerLabel")}
                </dt>
                <dd className="mt-1 text-slate-200">
                  {t("home.credentials.engineerValue")}
                </dd>
              </div>
              <div>
                <dt className="font-semibold text-sky-300">
                  {t("home.credentials.focusLabel")}
                </dt>
                <dd className="mt-1 text-slate-200">
                  {t("home.credentials.focusValue")}
                </dd>
              </div>
              <div>
                <dt className="font-semibold text-sky-300">
                  {t("home.credentials.toolsLabel")}
                </dt>
                <dd className="mt-1 text-slate-200">
                  {t("home.credentials.toolsValue")}
                </dd>
              </div>
              <div>
                <dt className="font-semibold text-sky-300">
                  {t("home.credentials.phoneLabel")}
                </dt>
                <dd className="mt-1">
                  <a
                    href={PHONE_HREF}
                    className="text-slate-200 underline-offset-2 hover:underline"
                  >
                    {PHONE_DISPLAY}
                  </a>
                </dd>
              </div>
            </dl>
            <Link
              to="/tools"
              className="mt-8 inline-flex text-sm font-semibold text-sky-300 underline-offset-4 hover:underline"
            >
              {t("home.credentials.toolsLink")}
            </Link>
          </div>
        </div>
      </section>

      {/* Final CTA */}
      <section className="bg-sky-600 py-16 md:py-20">
        <div className="mx-auto max-w-4xl px-4 text-center text-white md:px-8">
          <h2 className="text-3xl font-bold tracking-tight sm:text-4xl">
            {t("home.cta.title")}
          </h2>
          <p className="mx-auto mt-4 max-w-2xl text-sky-50/95">
            {t("home.cta.subtitle")}
          </p>
          <div className="mt-8 flex flex-col items-center justify-center gap-3 sm:flex-row">
            <Link
              to="/contact"
              className="inline-flex items-center justify-center rounded-md bg-white px-7 py-3 text-sm font-semibold text-sky-700 transition hover:bg-sky-50"
            >
              {t("home.cta.primary")}
            </Link>
            <a
              href={PHONE_HREF}
              className="inline-flex items-center justify-center rounded-md border border-white/70 px-7 py-3 text-sm font-semibold text-white transition hover:bg-white/10"
            >
              {PHONE_DISPLAY}
            </a>
          </div>
        </div>
      </section>

      {SHOW_PRICING ? <Pricing /> : null}
    </>
  );
};

export default Home;
