import { useId } from "react";
import { translate } from "./i18n";
import { Icon, type IconName } from "./ui";

interface ThemeProps { language: string; theme: string; onTheme: (value: string) => void; compact?: boolean }
interface LanguageProps { language: string; onLanguage: (value: string) => void; compact?: boolean }
type Props = ThemeProps & LanguageProps;

export const languages = [["es", "Español", "ES"], ["en", "English", "EN"]] as const;

export function ThemePicker({ language, theme, onTheme, compact = false }: ThemeProps) {
  const name = useId();
  const t = (key: string) => translate(language, key);
  const options: [string, IconName][] = [["light", "sun"], ["dark", "moon"], ["system", "assets"]];
  return <fieldset className="preference-group" role="radiogroup" aria-label={t("theme")}>
    <legend>{t("theme")}</legend>
    <div className="segmented">{options.map(([value, icon]) => <label key={value} title={t(value)}>
      <input type="radio" name={name} value={value} checked={theme === value} onChange={() => onTheme(value)} />
      <span><Icon name={icon} />{!compact && t(value)}{compact && <span className="sr-only">{t(value)}</span>}</span>
    </label>)}</div>
  </fieldset>;
}

export function LanguagePicker({ language, onLanguage, compact = false }: LanguageProps) {
  const name = useId();
  return <fieldset className="preference-group" role="radiogroup" aria-label={translate(language, "language")}>
    <legend>{translate(language, "language")}</legend>
    <div className="segmented">{languages.map(([value, label, short]) => <label key={value} title={label}>
      <input type="radio" name={name} aria-label={label} value={value} checked={language === value} onChange={() => onLanguage(value)} />
      <span>{compact ? short : label}</span>
    </label>)}</div>
  </fieldset>;
}

export function Preferences({ language, theme, onLanguage, onTheme, compact = false }: Props) {
  return <div className={compact ? "preferences is-compact" : "preferences"}>
    <ThemePicker language={language} theme={theme} onTheme={onTheme} compact={compact} />
    {!compact && <hr className="preference-divider" />}
    <LanguagePicker language={language} onLanguage={onLanguage} compact={compact} />
  </div>;
}
