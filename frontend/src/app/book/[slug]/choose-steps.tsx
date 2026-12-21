"use client";

import { ChoiceButton } from "@/components/public/choice-button";
import { Notice } from "@/components/ui/notice";
import type { PublicService } from "@/lib/api/types";
import { formatDuration } from "@/lib/format/datetime";
import { formatMoney } from "@/lib/format/money";

import { BackButton, StepHeading } from "./step-heading";

export function ServiceStep({
  services,
  selectedId,
  focus,
  error,
  onChoose,
}: {
  services: PublicService[];
  selectedId: string | null;
  focus: boolean;
  error: string | null;
  onChoose: (service: PublicService) => void;
}) {
  return (
    <div className="flex flex-col gap-2">
      <StepHeading focus={focus}>Choose a service</StepHeading>
      {error && <Notice tone="warning">{error}</Notice>}
      <ul className="flex flex-col gap-1">
        {services.map((service) => (
          <li key={service.id}>
            <ChoiceButton
              selected={service.id === selectedId}
              title={service.name}
              detail={formatDuration(service.duration_minutes)}
              aside={formatMoney(service.price_minor, service.currency)}
              onClick={() => onChoose(service)}
            />
          </li>
        ))}
      </ul>
    </div>
  );
}

export function StaffStep({
  service,
  selectedId,
  focus,
  onChoose,
  onBack,
}: {
  service: PublicService;
  selectedId: string | null;
  focus: boolean;
  onChoose: (staffId: string | null) => void;
  onBack: () => void;
}) {
  return (
    <div className="flex flex-col gap-2">
      <BackButton onClick={onBack} />
      <StepHeading focus={focus}>Who would you like?</StepHeading>
      <p className="text-ink-muted">{service.name}</p>
      <ul className="flex flex-col gap-1">
        <li>
          <ChoiceButton
            selected={selectedId === null}
            title="Any available"
            detail="The most open times. Whoever is free will see you."
            onClick={() => onChoose(null)}
          />
        </li>
        {service.staff.map((person) => (
          <li key={person.id}>
            <ChoiceButton selected={person.id === selectedId} title={person.name} onClick={() => onChoose(person.id)} />
          </li>
        ))}
      </ul>
    </div>
  );
}
