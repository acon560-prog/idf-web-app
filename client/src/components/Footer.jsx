import React from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";

function Footer() {
  const { t } = useTranslation();
  const year = new Date().getFullYear();

  return (
    <footer className="border-t border-slate-200 bg-slate-100 text-sm text-slate-600">
      <div className="mx-auto flex max-w-6xl flex-col gap-4 px-4 py-8 md:flex-row md:items-start md:justify-between md:px-8">
        <div>
          <Link to="/" className="flex items-center gap-2 font-semibold text-slate-800">
            <img src="/civispec-logo-dark.svg" alt="" className="h-9 w-auto" />
            CiviSpec
          </Link>
          <p className="mt-1">Fernando Davila, P.Eng. — OIQ 5037615</p>
          <p className="mt-1">
            <a
              href="tel:+14388247573"
              className="underline-offset-2 hover:underline"
            >
              438-824-7573
            </a>
          </p>
          <p className="mt-3 text-xs text-slate-500">
            © {year} CiviSpec. {t("footer.rights", { defaultValue: "All rights reserved." })}
          </p>
        </div>
        <nav className="flex flex-wrap gap-x-5 gap-y-2">
          <Link to="/services" className="hover:text-slate-900">
            {t("nav.services")}
          </Link>
          <Link to="/about" className="hover:text-slate-900">
            {t("nav.about")}
          </Link>
          <Link to="/contact" className="hover:text-slate-900">
            {t("nav.contact")}
          </Link>
          <Link to="/tools" className="hover:text-slate-900">
            {t("nav.tools")}
          </Link>
          <Link to="/disclaimer" className="hover:text-slate-900">
            {t("nav.disclaimer")}
          </Link>
        </nav>
      </div>
    </footer>
  );
}

export default Footer;
