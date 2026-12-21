import type { Person, StreamIn } from "@fireplan/api-client";
import { useState } from "react";
import { View } from "react-native";

import { Badge, Button, Card, EmptyRow, ListRow } from "@/components";
import { STREAM_KIND_LABELS, describeStream } from "@/lib/planner";

import { StreamForm } from "./StreamForm";

type Editing = { mode: "create" } | { mode: "edit"; stream: StreamIn } | null;

export function StreamsCard({
  streams,
  people,
  onChange,
}: {
  streams: StreamIn[];
  people: Person[];
  onChange: (streams: StreamIn[]) => void;
}) {
  const [editing, setEditing] = useState<Editing>(null);
  return (
    <Card
      title="Income and contributions"
      description="Salaries, pension contributions, State and DB pensions, rental income and one-offs such as an inheritance. Contributions stop at retirement."
      action={editing === null ? <Button title="Add" size="sm" onPress={() => setEditing({ mode: "create" })} /> : null}
    >
      {editing ? (
        <View className="mb-4 rounded-lg border border-slate-200 bg-slate-50 p-4">
          <StreamForm
            key={editing.mode === "edit" ? editing.stream.id : "new"}
            stream={editing.mode === "edit" ? editing.stream : undefined}
            people={people}
            onCancel={() => setEditing(null)}
            onSave={(stream) => {
              if (editing.mode === "edit") {
                onChange(streams.map((s) => (s.id === editing.stream.id ? { ...stream, id: s.id } : s)));
              } else {
                const id = `s-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
                onChange([...streams, { ...stream, id }]);
              }
              setEditing(null);
            }}
          />
        </View>
      ) : null}
      {streams.length === 0 ? (
        editing ? null : (
          <EmptyRow message="Nothing yet. Add your salary, pension contributions and State Pension for a realistic plan." />
        )
      ) : (
        <View>
          {streams.map((stream, index) => (
            <ListRow
              key={stream.id ?? index}
              last={index === streams.length - 1}
              title={stream.name}
              subtitle={describeStream(stream, people)}
              badges={<Badge label={STREAM_KIND_LABELS[stream.kind].split(" (")[0] ?? stream.kind} />}
              actions={
                <>
                  <Button
                    title="Edit"
                    variant="secondary"
                    size="sm"
                    accessibilityLabel={`Edit ${stream.name}`}
                    onPress={() => setEditing({ mode: "edit", stream })}
                  />
                  <Button
                    title="Remove"
                    variant="secondary"
                    size="sm"
                    accessibilityLabel={`Remove ${stream.name}`}
                    onPress={() => onChange(streams.filter((s) => s !== stream))}
                  />
                </>
              }
            />
          ))}
        </View>
      )}
    </Card>
  );
}
