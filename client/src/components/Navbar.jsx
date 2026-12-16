import React, { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../context/AuthContext.jsx";
import LanguageToggle from "./LanguageToggle.jsx";
import { useTranslation } from "react-i18next";

function Navbar() {
  const [menuOpen, setMenuOpen] = useState(false);
  const { user, logout } = useAuth();
  const isAdmin = user?.role === "admin";
  const { t } = useTranslation();
  const location = useLocation();
  const navigate = useNavigate();

  const closeMenu = () => setMenuOpen(false);

  const goToExperience = (event) => {
    closeMenu();
    if (location.pathname !== "/") return;
    event.preventDefault();
    document.getElementById("experience")?.scrollIntoView({ behavior: "smooth" });
    if (location.hash !== "#experience") {
      navigate({ pathname: "/", hash: "#experience" });
    }
  };

  const linkClass = "hover:underline";
  const toolsClass = "hover:underline text-sky-300";

  return (
    <nav className="bg-gray-800 text-white">
      <div className="mx-auto flex max-w-6xl items-center justify-between px-4 py-4">
        <Link to="/" className="flex items-center gap-2 text-xl font-bold tracking-tight">
          <img src="/civispec-logo.svg" alt="" className="h-10 w-auto" />
          CiviSpec
        </Link>
        <ul className="hidden items-center space-x-6 md:flex">
          <li>
            <Link to="/" className={linkClass}>
              {t("nav.home")}
            </Link>
          </li>
          <li>
            <Link to="/services" className={linkClass}>
              {t("nav.services")}
            </Link>
          </li>
          <li>
            <Link to="/#experience" className={linkClass} onClick={goToExperience}>
              {t("nav.experience")}
            </Link>
          </li>
          <li>
            <Link to="/about" className={linkClass}>
              {t("nav.about")}
            </Link>
          </li>
          <li>
            <Link to="/contact" className={linkClass}>
              {t("nav.contact")}
            </Link>
          </li>
          <li>
            <Link to="/tools" className={toolsClass}>
              {t("nav.tools")}
            </Link>
          </li>
          {isAdmin && (
            <li>
              <Link to="/admin" className={linkClass}>
                Admin
              </Link>
            </li>
          )}
          <li>
            <LanguageToggle />
          </li>
          <li>
            <Link to="/start" className="font-semibold text-yellow-300 hover:underline">
              {t("nav.start")}
            </Link>
          </li>
          {user && (
            <li>
              <button type="button" onClick={logout} className="hover:underline">
                {t("nav.logout")}
              </button>
            </li>
          )}
        </ul>

        <button
          className="text-white focus:outline-none md:hidden"
          onClick={() => setMenuOpen(!menuOpen)}
          aria-label="Menu"
        >
          ☰
        </button>
      </div>

      {menuOpen && (
        <ul className="space-y-2 bg-gray-700 px-4 pb-4 md:hidden">
          <li>
            <Link to="/" onClick={closeMenu}>
              {t("nav.home")}
            </Link>
          </li>
          <li>
            <Link to="/services" onClick={closeMenu}>
              {t("nav.services")}
            </Link>
          </li>
          <li>
            <Link to="/#experience" onClick={goToExperience}>
              {t("nav.experience")}
            </Link>
          </li>
          <li>
            <Link to="/about" onClick={closeMenu}>
              {t("nav.about")}
            </Link>
          </li>
          <li>
            <Link to="/contact" onClick={closeMenu}>
              {t("nav.contact")}
            </Link>
          </li>
          <li>
            <Link to="/tools" onClick={closeMenu} className="text-sky-300">
              {t("nav.tools")}
            </Link>
          </li>
          {isAdmin && (
            <li>
              <Link to="/admin" onClick={closeMenu}>
                Admin
              </Link>
            </li>
          )}
          <li>
            <LanguageToggle />
          </li>
          <li>
            <Link
              to="/start"
              onClick={closeMenu}
              className="font-semibold text-yellow-300"
            >
              {t("nav.start")}
            </Link>
          </li>
          {user && (
            <li>
              <button
                type="button"
                onClick={() => {
                  logout();
                  closeMenu();
                }}
                className="hover:underline"
              >
                {t("nav.logout")}
              </button>
            </li>
          )}
        </ul>
      )}
    </nav>
  );
}

export default Navbar;
