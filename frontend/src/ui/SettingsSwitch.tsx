import { useId } from "react";

type Props = {
  label: string;
  description?: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (checked: boolean) => void;
};

export function SettingsSwitch({ label, description, checked, disabled, onChange }: Props) {
  const descriptionId = useId();
  const copy = description ? <span className="settings-switch-copy">
    <span className="settings-switch-label">{label}</span>
    <small id={descriptionId} className="settings-switch-desc">{description}</small>
  </span> : <span>{label}</span>;

  return <div className="settings-switch">
    {copy}
    <label className="switch-target">
      <input type="checkbox" role="switch" {...{ switch: "" }} aria-label={label}
        aria-describedby={description ? descriptionId : undefined}
        checked={checked} disabled={disabled}
        onChange={event => onChange(event.currentTarget.checked)}/>
      <span className="switch-track" aria-hidden="true"/>
    </label>
  </div>;
}
