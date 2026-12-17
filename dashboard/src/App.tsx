import { useNavigate, NavLink, Navigate, Route, Routes } from "react-router";
import { chooseAppearance } from "./appearance";
import { signOut } from "./auth";
import { ClaimPage } from "./ClaimPage";
import { ConfigurationPage } from "./ConfigurationPage";
import { Copilot } from "./Copilot";
import { ImprovementPage } from "./ImprovementPage";
import { QueuePage } from "./QueuePage";
import { ScoreboardPage } from "./ScoreboardPage";
import { SettingsPage } from "./SettingsPage";
import { SignInPage } from "./SignInPage";
import { useAppearance } from "./useAppearance";
import { useSession } from "./useSession";
import type { ReactNode } from "react";

function Header() {
  const session = useSession();
  const navigate = useNavigate();
  const choice = useAppearance();

  return (
    <header className="header">
      <div className="brand">
        <h1>UnderCover</h1>
        <p className="tagline">Travel claims</p>
      </div>
      <nav className="nav">
        <NavLink to="/">Queue</NavLink>
        <NavLink to="/scoreboard">Scoreboard</NavLink>
        <NavLink to="/configuration">Configuration</NavLink>
        <NavLink to="/improvement">Improvement</NavLink>
        <NavLink to="/settings">Settings</NavLink>
        {session ? <span>{session.name}</span> : null}
        {session ? (
          <button
            type="button"
            className="secondary"
            onClick={() => {
              void signOut().then(() => navigate("/sign-in"));
            }}
          >
            Sign out
          </button>
        ) : null}
        <button
          type="button"
          className="secondary"
          onClick={() => {
            chooseAppearance(choice === "light" ? "dark" : "light");
          }}
        >
          {choice === "light" ? "Dark mode" : "Light mode"}
        </button>
      </nav>
    </header>
  );
}

function SignedIn({ children }: Readonly<{ children: ReactNode }>) {
  const session = useSession();
  let body: ReactNode = children;
  if (session === undefined) body = <p>Checking your sign-in.</p>;
  else if (session === null) body = <Navigate to="/sign-in" replace />;
  return body;
}

export function App() {
  return (
    <div className="app-frame">
      <div className="shell">
        <Header />
        <Routes>
          <Route path="/sign-in" element={<SignInPage />} />
          <Route
            path="/"
            element={
              <SignedIn>
                <QueuePage />
              </SignedIn>
            }
          />
          <Route
            path="/scoreboard"
            element={
              <SignedIn>
                <ScoreboardPage />
              </SignedIn>
            }
          />
          <Route
            path="/scoreboard/:runId"
            element={
              <SignedIn>
                <ScoreboardPage />
              </SignedIn>
            }
          />
          <Route
            path="/claims/:claimId"
            element={
              <SignedIn>
                <ClaimPage />
              </SignedIn>
            }
          />
          <Route
            path="/configuration"
            element={
              <SignedIn>
                <ConfigurationPage />
              </SignedIn>
            }
          />
          <Route
            path="/instructions"
            element={<Navigate to="/configuration" replace />}
          />
          <Route
            path="/improvement"
            element={
              <SignedIn>
                <ImprovementPage />
              </SignedIn>
            }
          />
          <Route
            path="/settings"
            element={
              <SignedIn>
                <SettingsPage />
              </SignedIn>
            }
          />
        </Routes>
      </div>
      <Copilot />
    </div>
  );
}
