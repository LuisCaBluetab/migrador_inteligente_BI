class FieldResolver:

    @staticmethod
    def build_lookup(dataset):
        lookup = {}
        for field in dataset.fields:
            if field.mstr_id:
                lookup[str(field.mstr_id).strip().upper()] = {
                    "name": field.name,
                    "physical_name": field.physical_name,
                    "type": field.type,
                    "data_type": field.data_type
                }
        return lookup

    @staticmethod
    def enrich_visuals(visuals, lookup):
        for visual in visuals:
            for axis in [visual.x_axis, visual.y_axis, visual.color_by]:
                for field in axis:
                    if not field.field_id:
                        continue

                    normalized_id = str(field.field_id).strip().upper()
                    metadata = lookup.get(normalized_id)

                    if metadata:
                        # Si existe mapeo en el dataset, enriquece con el nombre físico de la DB
                        field.field_name = metadata.get("physical_name") or metadata.get("name")
                    
                    # Si 'metadata' es None (ej: Métricas locales derivadas como Duración Llamada),
                    # se omite el bloque y se preserva el nombre comercial ya extraído por el VisualParser.
                    
        return visuals