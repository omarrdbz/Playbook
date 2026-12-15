#!/usr/bin/env python3
"""Inventario de accesos de Azure DevOps Services. Python 3.11+, solo GET."""
import argparse
import base64
import csv
import getpass
import gzip
import json
import logging
import os
import re
import time
import warnings
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import datetime, timezone
from http.client import HTTPException
from itertools import islice
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

CORE = "dev.azure.com"
GRAPH = "vssps.dev.azure.com"
MEM = "vsaex.dev.azure.com"
PREVIEW = "7.1-preview.1"

COLUMNS = {
    "01_users": "user_id descriptor name email upn principal_name subject_kind meta_type origin origin_id entra_id ado_status entra_status license account_license msdn_license licensing_source license_assignment rule_ids created_utc last_org_access_utc inactive_days activity_review",
    "02_projects": "project_id project description state visibility last_update_utc",
    "03_groups": "group_id descriptor name principal_name description origin origin_id domain scope project_id project classification requires_ms_graph",
    "04_memberships": "member_descriptor member_id member_kind member_name group_descriptor group_id group membership depth path resolution requires_ms_graph",
    "05_project_access": "user_id descriptor name email project_id project group_descriptor group role license license_assignment assignment_source membership project_inheritance last_org_access_utc evidence resolution requires_ms_graph path source_resolution normalized_role matched_group_descriptor project_resolution",
    "06_group_rules": "rule_id group_descriptor group license account_license msdn_license licensing_source project_id project role role_name status last_executed_utc requires_ms_graph",
    "07_service_identities": "identity_id descriptor name principal_name email kind origin origin_id application_id domain meta_type ado_status license license_assignment last_org_access_utc project_ids rule_ids",
    "08_permissions": "category namespace_id namespace resource_token acl_descriptor descriptor subject_name action action_display bit priority explicit inherited effective_reported inherit_permissions allow deny inherited_allow inherited_deny effective_allow effective_deny",
    "09_findings": "classification code subject related detail category requires_review",
}

# Una observación puede ser útil para auditoría sin requerir una acción del responsable.
RISK = {"membresia_administrativa_probable", "rol_administrativo", "permiso_individual_sensible"}
ACCESS_REVIEW = {"asignacion_sin_ruta", "pendiente_activacion", "conciliar_acceso_entra"}
OPTIMIZE = {"inactividad", "licencia_sin_proyecto_visible"}
TECHNICAL = {"identidad_sin_resolver", "identidad_acl_sin_resolver", "ciclo", "proyecto_sin_identificar",
             "fecha_futura", "fecha_acceso_invalida", "membresia_duplicada"}


def excel(value):
    """Evita que el contenido de campos de texto se abra como fórmula."""
    if isinstance(value, str) and value.lstrip(" \t\r\n\ufeff").startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


class Report:
    def __init__(self, folder, stack, org, now):
        self.now = now
        self.common = (org, now.isoformat(timespec="seconds").replace("+00:00", "Z"))
        self.count = Counter()
        self.files = {}
        self.errors = 0
        self.failures = defaultdict(set)
        for name, fields in COLUMNS.items():
            f = stack.enter_context((folder / (name + ".csv")).open("x", encoding="utf-8-sig", newline=""))
            writer = csv.writer(f)
            writer.writerow(fields.split() + ["organization", "extracted_utc"])
            self.files[int(name[:2])] = writer

    def row(self, number, *fields):
        self.files[number].writerow(map(excel, fields + self.common))
        self.count[number] += 1

    def review(self, code, subject, related="", detail="", *, possible_custom=False):
        if code in RISK:
            category = "riesgos_acceso"
        elif code in ACCESS_REVIEW:
            category = "revision_accesos"
        elif code in OPTIMIZE or (code == "grupo_sin_miembros_visibles" and possible_custom):
            category = "optimizacion"
        else:
            category = "informacion_calidad"
        attention = category != "informacion_calidad" or code in TECHNICAL
        self.row(9, "candidato_a_revision" if attention else "informativo", code,
                 subject, related, detail, category, attention)

    def gap(self, source, reason, ref=""):
        self.errors += 1
        self.failures[source].add(ref)
        self.row(9, "cobertura_parcial", "consulta_incompleta", source, ref, reason,
                 "informacion_calidad", False)
        if self.errors <= 10:
            logging.warning("%s: %s", source, reason)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Api:
    def __init__(self, org, pat, report):
        self.org = org
        self.auth = "Basic " + base64.b64encode((":" + pat).encode()).decode()
        self.opener = build_opener(NoRedirect())
        self.report = report
        self.successes = 0

    def get(self, host, route, source, ref="", version="7.1", **params):
        query = urlencode({"api-version": version, **params})
        url = f"https://{host}/{self.org}/_apis/{route}?{query}"
        request = Request(url, method="GET", headers={"Accept": "application/json"})
        request.add_unredirected_header("Authorization", self.auth)
        for attempt in range(4):
            delay = 2 ** attempt
            try:
                with self.opener.open(request, timeout=60) as response:
                    headers = response.headers
                    data = json.load(response)
                if not isinstance(data, dict):
                    raise ValueError
                self.successes += 1
                if headers.get("Retry-After", "").isdigit():
                    time.sleep(int(headers["Retry-After"]))
                return data, headers.get("X-MS-ContinuationToken")
            except HTTPError as exc:
                reason = f"HTTP {exc.code}"
                retry = exc.headers.get("Retry-After", "")
                exc.close()
                if exc.code not in (408, 429, 500, 502, 503, 504):
                    break
                if retry.isdigit():
                    delay = max(delay, int(retry))
            except (OSError, HTTPException):
                reason = "Error de conexión, TLS o tiempo de espera"
            except ValueError:
                reason = "Respuesta JSON inesperada"
                break
            if attempt < 3:
                logging.info("Reintento de %s en %d s", source, delay)
                time.sleep(delay)
        self.report.gap(source, reason, ref)
        return None, None

    def rows(self, host, route, source, ref="", version="7.1", **params):
        """Solo pagina operaciones que documentan continuationToken."""
        seen = set()
        total = 0
        while True:
            body, token = self.get(host, route, source, ref, version, **params)
            if body is None:
                return
            if route == "userentitlements":
                page = body.get("items")
                token = body.get("continuationToken") or token
            else:
                page = body.get("value")
            if not isinstance(page, list):
                self.report.gap(source, "Falta la lista de resultados", ref)
                return
            for obj in page:
                if isinstance(obj, dict):
                    total += 1
                    yield obj
                else:
                    self.report.gap(source, "Elemento inválido", ref)
            if not token:
                if route == "userentitlements" and body.get("totalCount", total) != total:
                    self.report.gap(source, "El total difiere de los registros recibidos", ref)
                return
            if route not in ("projects", "userentitlements", "graph/groups", "graph/users",
                             "graph/serviceprincipals") or token in seen:
                self.report.gap(source, "Continuación no documentada o repetida", ref)
                return
            seen.add(token)
            params["continuationToken"] = token

    def storage_key(self, descriptor):
        data, _ = self.get(GRAPH, "graph/storagekeys/" + quote(descriptor, safe=""),
                           "Storage Keys", descriptor)
        if data is not None and not data.get("value"):
            self.report.gap("Storage Keys", "Sin identificador", descriptor)
        return (data or {}).get("value")


def utc_date(value):
    if not value:
        return None
    try:
        date = datetime.fromisoformat(value)
        if date.year > 1 and date.tzinfo:
            return date.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        pass
    return None


def iso(value):
    date = utc_date(value)
    return date.isoformat().replace("+00:00", "Z") if date else ""


def license_data(level):
    account = level.get("accountLicenseType")
    msdn = level.get("msdnLicenseType")
    label = level.get("licenseDisplayName")
    if not label:
        label = next((x for x in (msdn, account) if x and x.lower() != "none"), "")
    return label, account, msdn, level.get("licensingSource")


def aad(obj):
    return (obj.get("origin") or "").lower() == "aad"


ADMINS = {"project administrators", "project collection administrators",
          "build administrators", "project collection build administrators", "release administrators"}
BUILTIN = ADMINS | {"readers", "contributors", "project valid users", "project collection valid users",
                    "project collection service accounts", "project collection build service accounts",
                    "project collection proxy service accounts", "project collection test service accounts"}


def group_info(g, projects):
    domain = (g.get("domain") or "").lower()
    pid, scope = "", "desconocido"
    if (g.get("origin") or "").lower() == "vsts":
        prefix = "vstfs:///classification/teamproject/"
        if domain.startswith(prefix):
            pid = domain[len(prefix):].strip("/")
            scope = "proyecto" if pid else "desconocido"
        elif domain.startswith("vstfs:///framework/identitydomain/"):
            scope = "organizacion"
        known = (g.get("displayName") or "").casefold() in BUILTIN
        kind = "nativo_probable" if known else "posible_personalizado"
    else:
        kind = "entra" if aad(g) else "desconocido"
    return scope, pid, projects.get(pid, ""), kind


def get_groups(api, projects, rules):
    report = api.report
    groups = {}
    for rule in rules:
        g = rule.get("group") or {}
        if g.get("descriptor"):
            groups[g["descriptor"]] = dict(g, id=rule.get("id"))
    for g in api.rows(GRAPH, "graph/groups", "Grupos", version=PREVIEW):
        d = g.get("descriptor")
        if not d:
            report.gap("Grupos", "Falta descriptor", g.get("displayName"))
            continue
        groups[d] = {**groups.get(d, {}), **g}
    for d, g in groups.items():
        g["id"] = g.get("id") or api.storage_key(d)
        scope, pid, project, kind = group_info(g, projects)
        g["project_id"] = pid
        g["classification"] = kind
        report.row(3, g["id"], d, g.get("displayName"), g.get("principalName"), g.get("description"),
                   g.get("origin"), g.get("originId"), g.get("domain"), scope, pid, project, kind, aad(g))
        if aad(g):
            report.review("conciliar_grupo_entra", d, g.get("originId"), "Membresía interna potencialmente parcial")
        if pid and pid not in projects:
            report.review("proyecto_no_visible", d, pid)
        if scope == "desconocido" and not aad(g):
            report.review("alcance_sin_resolver", d, g.get("domain"))
    for pid in projects.keys() - {g["project_id"] for g in groups.values()}:
        report.review("proyecto_sin_grupos_visibles", pid, projects[pid])
    return groups


def identity_type(person):
    if person.get("subjectKind") == "servicePrincipal":
        return "service_principal"
    if person.get("origin") == "vsts" and person.get("domain") == "Build":
        return "build_service"
    if (person.get("descriptor") or "").startswith("svc."):
        return "service"
    if person.get("origin") == "vsts" and person.get("domain") == "LOCAL AUTHORITY":
        return "probable_service"
    return "user"


def get_people(api):
    report = api.report
    people = {}
    for route, kind in (("users", "user"), ("serviceprincipals", "service_principal")):
        for person in api.rows(GRAPH, "graph/" + route, route, version=PREVIEW):
            d = person.get("descriptor")
            if not d:
                report.gap(route, "Falta descriptor", person.get("displayName"))
                continue
            identity = kind if kind == "service_principal" else identity_type(person)
            people[d] = dict(person, kind=identity)
    for ent in api.rows(MEM, "userentitlements", "Licencias y proyectos", select="license,projects,groupRules"):
        user = ent.get("user") or {}
        d = user.get("descriptor")
        if not d:
            report.review("identidad_sin_resolver", ent.get("id"), detail="Entitlement sin descriptor")
            if not ent.get("id"):
                report.gap("Licencias", "Sin id ni descriptor")
                continue
        key = d or "id:" + ent["id"]
        person = people.setdefault(key, {})
        person.update({k: v for k, v in user.items() if v is not None})
        person.setdefault("kind", identity_type(person))
        person["ent"] = ent
    return people


def export_rules(report, rules, projects):
    for rule in rules:
        g = rule.get("group") or {}
        for item in rule.get("projectEntitlements") or [{}]:
            p, role = item.get("projectRef") or {}, item.get("group") or {}
            pid = (p.get("id") or "").lower()
            report.row(6, rule.get("id"), g.get("descriptor"), g.get("displayName"),
                       *license_data(rule.get("licenseRule") or {}), pid, p.get("name") or projects.get(pid),
                       role.get("groupType"), role.get("displayName"), rule.get("status"),
                       iso(rule.get("lastExecuted")), aad(g))


def activity_review(status, inactive, raw_last, days):
    """Distingue el estado informado del uso observado, incluso si han pasado cero días."""
    if status in ("disabled", "pendingDisabled"):
        return "deshabilitado"
    if status == "pending":
        if inactive is not None:
            return "pendiente_con_acceso"
        if not raw_last or str(raw_last).startswith("0001-01-01"):
            return "pendiente_activacion"
    if status == "active" and inactive is not None:
        return "activo_con_acceso" if inactive <= days else "activo_sin_acceso_reciente"
    return "sin_informacion_suficiente"


def export_people(api, people, projects, days):
    report = api.report
    for key, p in people.items():
        ent = p.get("ent", {})
        d, name, email = p.get("descriptor"), p.get("displayName"), p.get("mailAddress")
        uid = ent.get("id") or api.storage_key(d)
        if p["kind"] == "service_principal" and uid and not ent:
            data, _ = api.get(MEM, "serviceprincipalentitlements/" + quote(uid, safe=""),
                              "Licencias de servicio", d, PREVIEW)
            ent = data or {}
            sp = ent.get("servicePrincipal") or {}
            if sp.get("metaType"):
                p["metaType"] = sp["metaType"]
        level = ent.get("accessLevel") or {}
        lic = license_data(level)
        assignment = level.get("assignmentSource")
        last = iso(ent.get("lastAccessedDate"))
        p.update(id=uid, license=lic[0], assignment=assignment, last=last)
        principal, origin_id = p.get("principalName"), p.get("originId")
        status = level.get("status")
        ids = [r["id"] for r in ent.get("groupAssignments") or [] if r.get("id")]
        if p["kind"] != "user":
            pids = [(r.get("projectRef") or {}).get("id") for r in ent.get("projectEntitlements") or []]
            report.row(7, uid, d, name, principal, email, p["kind"], p.get("origin"), origin_id,
                       p.get("applicationId"), p.get("domain"), p.get("metaType"), status, lic[0], assignment,
                       last, "|".join(filter(None, pids)), "|".join(ids))
            continue
        inactive = (report.now - utc_date(last)).days if last else None
        if inactive is not None and inactive < 0:
            inactive = None
            report.review("fecha_futura", key, last)
        review = activity_review(status, inactive, ent.get("lastAccessedDate"), days)
        report.row(1, uid, d, name, email, principal if aad(p) else "", principal, p.get("subjectKind"),
                   p.get("metaType"), p.get("origin"), origin_id, origin_id if aad(p) else "",
                   status, "no_consultado", *lic, assignment, "|".join(ids), iso(ent.get("dateCreated")),
                   last, inactive, review)
        if inactive is not None and inactive > days:
            report.review("inactividad", key, last, f"{inactive} días completos sin acceso a la organización")
        p["inactive"] = inactive is not None and inactive > days
        if review == "pendiente_con_acceso":
            report.review(review, key, last, "Azure DevOps informa pending y registra acceso a la organización.")
        elif review == "pendiente_activacion":
            report.review(review, key, status, "Sin fecha de acceso registrada. Verificar antes de actuar.")
        elif status == "pending" and not last:
            report.review("fecha_acceso_invalida", key, status, "La fecha de acceso no se pudo interpretar.")


def get_edges(api, groups, people):
    report = api.report
    parents = defaultdict(set)
    for i, d in enumerate(groups, 1):
        previous = report.errors
        count = 0
        route = "graph/memberships/" + quote(d, safe="")
        for edge in api.rows(GRAPH, route, "Membresías", d, PREVIEW, direction="down", depth=1):
            member = edge.get("memberDescriptor")
            if not member or edge.get("containerDescriptor") != d:
                report.gap("Membresías", "Relación sin miembro o contenedor inesperado", d)
                continue
            if d in parents[member]:
                report.review("membresia_duplicada", member, d)
                continue
            parents[member].add(d)
            count += 1
            if member not in people and member not in groups:
                report.review("identidad_sin_resolver", member, d)
        if count == 0 and report.errors == previous:
            kind = groups[d].get("classification")
            detail = {
                "nativo_probable": "Grupo predeterminado probable. Puede estar vacío por diseño.",
                "posible_personalizado": "Posible grupo personalizado. Verificar si sigue en uso.",
                "entra": "La visibilidad interna de Entra puede ser parcial. Confirmar en Microsoft Graph.",
            }.get(kind, "Sin miembros visibles. No se pudo determinar el tipo de grupo.")
            report.review("grupo_sin_miembros_visibles", d, detail=detail,
                          possible_custom=kind == "posible_personalizado")
        if i % 100 == 0:
            logging.info("Membresías consultadas de %d/%d grupos", i, len(groups))
    return parents


# El tipo del entitlement es la clave de rol. Nunca se compara su etiqueta libre.
PROJECT_ROLES = {
    "projectReader": "Readers",
    "projectContributor": "Contributors",
    "projectAdministrator": "Project Administrators",
}
PROJECT_PRIORITY = (
    "proyecto_sin_identificar", "asignacion_sin_ruta", "cobertura_insuficiente",
    "conciliar_entra", "conciliado", "asignacion_no_heredada", "ruta_visible",
)


def role_index(groups):
    """Solo grupos VSTS de ámbito de proyecto con nombre estándar único."""
    names = {name.casefold(): role for role, name in PROJECT_ROLES.items()}
    candidates = defaultdict(list)
    for d, g in groups.items():
        role = names.get((g.get("displayName") or "").strip().casefold())
        if role and g["project_id"] and (g.get("origin") or "").lower() == "vsts":
            candidates[g["project_id"], role].append(d)
    return candidates


def incomplete_groups(report, parents):
    # Una consulta fallida en un subgrupo también limita la visibilidad de sus superiores.
    pending = list(report.failures["Membresías"])
    affected = set()
    while pending:
        d = pending.pop()
        if d not in affected:
            affected.add(d)
            pending.extend(parents.get(d, ()))
    return affected


def risk_context(user):
    flags = []
    if (user.get("metaType") or "").casefold() == "guest":
        flags.append("Identidad invitada")
    if user.get("inactive"):
        flags.append("Supera el umbral de inactividad")
    return "".join(" · " + flag for flag in flags)


def reconcile_access(report, key, user, projects, candidates, affected, paths):
    """Compara las dos fuentes para una cuenta. Las evidencias conservan sus propias rutas."""
    entitlements = (user.get("ent") or {}).get("projectEntitlements") or []
    routes = defaultdict(list)
    for row in paths:
        routes[row["group_descriptor"]].append(row)
    assignments, findings = [], set()
    for item in entitlements:
        proj, role = item.get("projectRef") or {}, item.get("group") or {}
        pid = (proj.get("id") or "").lower()
        project = proj.get("name") or projects.get(pid)
        source, inherited = item.get("assignmentSource"), item.get("projectPermissionInherited")
        tag, label = role.get("groupType"), role.get("displayName")
        known = source not in (None, "", "none", "unknown") or inherited == "notInherited"
        row = dict(project_id=pid, project=project, group=label, role=tag,
                   assignment_source=source, membership="no_determinada", project_inheritance=inherited,
                   evidence="entitlement", normalized_role=tag if tag in PROJECT_ROLES else "",
                   source_resolution="reportado_sin_ruta" if known else "origen_desconocido")
        assignments.append(row)
        possible = candidates.get((pid, tag), [])
        target = possible[0] if len(possible) == 1 else None
        compatible = routes.get(target, [])
        reason = tag if tag in PROJECT_ROLES else f"{tag or 'Rol sin tipo'} ({label or 'sin nombre'})"
        if not pid:
            status = "proyecto_sin_identificar"
            findings.add((status, project or "", f"{reason} · Falta projectRef.id"))
        elif compatible and not report.failures["Grupos"]:
            row["matched_group_descriptor"] = target
            only_entra = all(p["requires_ms_graph"] for p in compatible)
            status = "conciliar_entra" if only_entra else "conciliado"
            row["requires_ms_graph"] = only_entra
            for path in compatible:
                path["matched_group_descriptor"] = target
                if not path["requires_ms_graph"]:
                    path["resolution"] = "conciliado"
            if only_entra:
                findings.add(("conciliar_acceso_entra", pid, reason + " · Confirmar en Microsoft Graph"))
        elif inherited == "notInherited":
            status = "asignacion_no_heredada"
        elif (not user.get("descriptor") or report.failures["Grupos"] or
              key in report.failures["Rutas"] or any(d in affected for d in possible)):
            status = "cobertura_insuficiente"
        else:
            status = "asignacion_sin_ruta"
            if tag not in PROJECT_ROLES:
                why = "Rol sin equivalencia automática"
            elif len(possible) > 1:
                why = "Hay varios grupos candidatos"
            elif not target:
                why = "Grupo estándar no identificado en el proyecto"
            else:
                why = "Sin ruta visible al grupo esperado"
            findings.add((status, pid, f"{reason} · {why}"))
        row["resolution"] = status
        if tag == "projectAdministrator" and not row.get("matched_group_descriptor"):
            findings.add(("rol_administrativo", pid, tag + risk_context(user)))

    for code, related, detail in sorted(findings):
        report.review(code, key, related, detail)

    # Una coincidencia en otro rol del mismo proyecto nunca oculta una excepción.
    states = defaultdict(set)
    for row in assignments + paths:
        pid = row["project_id"]
        if not (row["evidence"] == "membresia" and row.get("matched_group_descriptor")):
            states[pid].add(row["resolution"])
        if report.failures["Licencias y proyectos"] or key in report.failures["Rutas"] or report.failures["Grupos"]:
            states[pid].add("cobertura_insuficiente")
    summary = {pid: next(s for s in PROJECT_PRIORITY if s in seen) for pid, seen in states.items()}
    for row in assignments + paths:
        row.update(user_id=user["id"], descriptor=user.get("descriptor"), name=user.get("displayName"),
                   email=user.get("mailAddress"), license=user["license"], license_assignment=user["assignment"],
                   last_org_access_utc=user["last"], project_resolution=summary[row["project_id"]])
        report.row(5, *(row.get(k, "") for k in COLUMNS["05_project_access"].split()))
    lic = (user["license"] or "").strip().lower()
    if lic not in ("", "none") and not paths and not any(r["project_id"] or r["project"] for r in assignments):
        report.review("licencia_sin_proyecto_visible", key, user["license"],
                      "Validar visibilidad, grupos de Entra y cobertura antes de decidir")


def export_paths(report, parents, groups, people, projects):
    candidates = role_index(groups)
    normalized = {ds[0]: tag for (_, tag), ds in candidates.items() if len(ds) == 1}
    affected = incomplete_groups(report, parents)
    # Incluye usuarios sin ninguna ruta Graph. Solo se retienen las rutas del sujeto actual.
    subjects = dict.fromkeys(parents)
    subjects.update(dict.fromkeys(people))
    for member in subjects:
        paths = []
        admin_routes = defaultdict(Counter)
        obj = groups.get(member) or people.get(member) or {}
        kind = "group" if member in groups else obj.get("kind", "unknown")
        stack = [((member,), kind == "group" and aad(obj))]
        expanded = 0
        while stack:
            path, needs_graph = stack.pop()
            for target in sorted(parents.get(path[-1], ())):
                g = groups[target]
                route = path + (target,)
                proof = " > ".join(route)
                check = needs_graph or aad(g)
                mode = "directa" if len(path) == 1 else "indirecta"
                resolution = "conciliar_entra" if check else "ruta_visible"
                if kind == "unknown":
                    resolution = "identidad_sin_resolver"
                cycle = target in path
                if cycle:
                    if kind == "group" and member == target:
                        report.review("ciclo", member, target, proof)
                    if len(path) > 1:
                        continue
                    resolution = "ciclo"
                name, group = obj.get("displayName"), g.get("displayName")
                report.row(4, member, obj.get("id"), kind, name, target, g.get("id"), group,
                           mode, len(path), proof, resolution, check)
                if kind == "user":
                    pid = g["project_id"]
                    if (group or "").strip().casefold() in ADMINS and (g.get("origin") or "").lower() == "vsts":
                        admin_routes[target][mode] += 1
                        if check:
                            admin_routes[target]["entra"] += 1
                    elif mode == "directa":
                        report.review("membresia_directa", member, target, group)
                    if pid:
                        paths.append(dict(project_id=pid, project=projects.get(pid), group_descriptor=target,
                                          group=group, assignment_source="graph", membership=mode,
                                          evidence="membresia", resolution=resolution, requires_ms_graph=check,
                                          path=proof, source_resolution=resolution, normalized_role=normalized.get(target)))
                if not cycle and target in parents and kind != "unknown":
                    stack.append((route, check))
            expanded += 1
            if expanded >= 50000 and stack:
                report.gap("Rutas", "Límite de 50000 expansiones por sujeto", member)
                break
        if kind == "user":
            for target, counts in admin_routes.items():
                label = groups[target].get("principalName") or groups[target].get("displayName")
                detail = f"{label} · Rutas directas ({counts['directa']}) e indirectas ({counts['indirecta']})"
                if counts["entra"]:
                    detail += " · Confirmar rutas de Entra"
                report.review("membresia_administrativa_probable", member, target, detail + risk_context(obj))
            reconcile_access(report, member, obj, projects, candidates, affected, paths)


# Identificadores publicados por Microsoft. Las acciones y sus bits se leen en cada ejecución.
NAMESPACES = {
    "3e65f728-f8bc-4ecd-8764-7e378b19bfa7": "organizacion",
    "52d39943-cb85-4d7f-8fa8-c6baac873819": "proyectos",
    "2e9eb7ed-3c0a-47d4-87c1-0ffdd275fd87": "git",
    "33344d9c-fc72-4d6f-aba5-fa317101a7e9": "pipelines",
    "101eae8c-1709-47f9-b228-0e476c35b3ba": "agent_pools",
    "49b48001-ca20-4adc-8111-5b60c903a50c": "service_connections",
    "83d4c2e6-e57d-4d6e-892b-b87222b7ad20": "environments",
    "b7e84409-6553-448a-bbb2-af228e07cbeb": "library",
}
POLICY = {"EditPolicies", "PolicyExempt", "PullRequestBypassPolicy"}
PRIORITY = POLICY | {"ManagePermissions", "ForcePush", "EditBuildDefinition", "DeleteBuildDefinition",
                     "AdministerBuildPermissions", "Administer", "AdministerPermissions", "Manage",
                     "Owner", "GENERIC_WRITE", "MANAGE_PROPERTIES", "MANAGE_ENTERPRISE_POLICIES"}


def decision(allow, deny, bit):
    a = isinstance(allow, int) and allow & bit
    d = isinstance(deny, int) and deny & bit
    if a and d:
        return "Allow + Deny"
    if a or d:
        return "Allow" if a else "Deny"
    if isinstance(allow, int) and isinstance(deny, int):
        return "Not set"
    return "No reportado"


def audit_permissions(api, subjects):
    report = api.report
    namespaces = {(ns.get("namespaceId") or "").lower(): ns
                  for ns in api.rows(CORE, "securitynamespaces", "Espacios de seguridad")}
    if not namespaces:
        report.gap("Permisos", "Sin catálogo de espacios de seguridad")
        return
    # Traducción opcional de descriptores de ACL mediante la API Identities.
    mapped = {d: d for d in subjects}
    lookup = True
    for nid, area in NAMESPACES.items():
        ns = namespaces.get(nid, {})
        actions = [a for a in ns.get("actions") or [] if a.get("name") and isinstance(a.get("bit"), int)]
        if not actions:
            report.gap("Permisos", "Espacio o acciones no visibles", area)
            continue
        logging.info("Leyendo ACL de %s", area)
        previous = report.errors
        acls = list(api.rows(CORE, "accesscontrollists/" + nid, "ACL", area, includeExtendedInfo="true"))
        if not acls and previous == report.errors:
            report.review("sin_acl_visibles", area, nid)
        keys = {k for acl in acls for k in acl.get("acesDictionary") or {}}
        missing = sorted(keys - mapped.keys())
        for i in range(0, len(missing), 10):
            if not lookup:
                break
            batch = missing[i:i + 10]
            errors = report.errors
            for ident in api.rows(GRAPH, "identities", "Identidades de ACL", area, descriptors=",".join(batch)):
                if ident.get("descriptor") in batch and ident.get("subjectDescriptor"):
                    mapped[ident["descriptor"]] = ident["subjectDescriptor"]
            if report.errors != errors:
                lookup = False
        for k in missing:
            if mapped.get(k) not in subjects:
                report.review("identidad_acl_sin_resolver", k, area)
            mapped.setdefault(k, "")
        for acl in acls:
            if not isinstance(acl.get("acesDictionary"), dict):
                report.gap("ACL", "Falta el diccionario de entradas", area)
                continue
            for raw, ace in (acl.get("acesDictionary") or {}).items():
                d = mapped.get(raw)
                ext = ace.get("extendedInfo") or {}
                masks = (ace.get("allow"), ace.get("deny"), ext.get("inheritedAllow"),
                         ext.get("inheritedDeny"), ext.get("effectiveAllow"), ext.get("effectiveDeny"))
                for action in actions:
                    name, bit = action["name"], action["bit"]
                    category = "politicas_ramas" if area == "git" and name in POLICY else area
                    explicit = decision(*masks[:2], bit)
                    person = subjects.get(d, {})
                    if person.get("kind") == "user" and name in PRIORITY and explicit == "Allow":
                        report.review("permiso_individual_sensible", d, acl.get("token"),
                                      f"{category} · {name} · Allow explícito" + risk_context(person))
                    report.row(8, category, nid, ns.get("name"), acl.get("token"), raw, d,
                               subjects.get(d, {}).get("displayName"), name, action.get("displayName"),
                               bit, name in PRIORITY, explicit, decision(*masks[2:4], bit),
                               decision(*masks[4:], bit), acl.get("inheritPermissions"), *masks)


def inventory(api, days):
    report = api.report
    projects = {}
    logging.info("Leyendo proyectos, identidades y licencias")
    for p in api.rows(CORE, "projects", "Proyectos", stateFilter="all"):
        pid = (p.get("id") or "").lower()
        if not pid:
            report.gap("Proyectos", "Proyecto sin ID")
            continue
        projects[pid] = p.get("name")
        report.row(2, pid, p.get("name"), p.get("description"), p.get("state"),
                   p.get("visibility"), iso(p.get("lastUpdateTime")))
    people = get_people(api)
    export_people(api, people, projects, days)
    logging.info("Leyendo reglas y grupos")
    rules = list(api.rows(MEM, "groupentitlements", "Reglas de grupo"))
    export_rules(report, rules, projects)
    groups = get_groups(api, projects, rules)
    logging.info("Consultando membresías de %d grupos", len(groups))
    parents = get_edges(api, groups, people)
    export_paths(report, parents, groups, people, projects)
    audit_permissions(api, {**groups, **people})


def dashboard(folder, org, utc, days, demo=False):
    """Empaqueta solo los campos exportados. Cada bloque es JSON comprimido y Base64."""
    names = dict(enumerate(COLUMNS, 1))
    meta = {"org": org, "utc": utc, "days": days, "demo": demo, "files": names,
            "keys": {i: COLUMNS[name].split() for i, name in names.items()}}
    prefix, suffix = HTML.partition("<!--DATA-->")[::2]
    csv.field_size_limit(2**31 - 1)
    with (folder / "dashboard.html").open("x", encoding="utf-8", newline="\n") as html:
        html.write(prefix)
        html.write('<script type="application/json" id="meta">')
        html.write(json.dumps(meta).replace("<", "\\u003c"))
        html.write("</script>\n")
        for number, name in names.items():
            html.write(f'<script type="application/octet-stream" id="data{number}">\n')
            with (folder / (name + ".csv")).open(encoding="utf-8-sig", newline="") as stream:
                rows = csv.reader(stream)
                next(rows)
                while batch := [row[:-2] for row in islice(rows, 4000)]:
                    raw = json.dumps(batch, ensure_ascii=False, separators=(",", ":")).encode()
                    html.write(base64.b64encode(gzip.compress(raw, compresslevel=5)).decode() + "\n")
            html.write("</script>\n")
        html.write(suffix)


HTML = r'''<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'none'; base-uri 'none'; form-action 'none'">
<title>Accesos · Azure DevOps</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f4f7fb;color:#182942;font:14px/1.45 "Segoe UI",system-ui,sans-serif;--muted:#596c84;--line:#e0e6ef;--blue:#2359ce;--nav:#10213c}
button,input,select{font:inherit;color:inherit}button{background:none;border:0;padding:0;cursor:pointer;text-align:left}button:disabled{cursor:default;opacity:.48}button:focus-visible,input:focus,select:focus{outline:3px solid #72aafa;outline-offset:1px}
svg{display:block;flex:none}h1,h2,h3,p{margin:0}h1{font-size:30px;letter-spacing:-1px;line-height:1.2}h2{font-size:17px;letter-spacing:-.35px}h3{font-size:15px}p,small,.sub{color:var(--muted)}p{margin-top:5px}small,.sub{font-size:12px}.flex,.spread,.btn,.nav,.brand,.link,.mark,.pill,.ico{display:flex;align-items:center;gap:10px}.spread{justify-content:space-between}.wrap{flex-wrap:wrap}
aside{width:222px;position:fixed;inset:0 auto 0 0;background:var(--nav);color:#cbd8ef;display:flex;flex-direction:column;overflow:auto;padding:0 14px;z-index:5}
.brand{padding:24px 9px 28px;color:white;gap:12px}.brand b{font-size:17px;letter-spacing:-.45px}.brand small{display:block;color:#a7b9d4}.mark,.ico{justify-content:center;flex:none}
.label{font-size:10.5px;letter-spacing:1.55px;font-weight:650;margin:21px 12px 9px;color:#92a7c9}
.nav{padding:11px 13px;width:100%;gap:13px;margin:3px 0;border-radius:8px;font-weight:500;font-size:14px}
.nav svg{color:#a8beda}.nav:hover{background:#1d3354}.nav.active{background:#244672;color:white}.nav.active svg{color:#75ddf0}
footer{margin-top:auto;padding:28px 10px 20px}footer div{padding-top:16px;border-top:1px solid #304460;font-size:12px;color:#afc1d8}
main{margin-left:222px}header{padding:0 3.2%;min-height:66px;background:white;border-bottom:1px solid var(--line);font-size:13px}header .flex{min-width:0}#org{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:32vw}#stamp{color:var(--muted)}
#content{max-width:1600px;margin:auto;padding:28px 3.2% 42px}.title{margin-bottom:23px}.btn{font-size:13px;font-weight:600;border-radius:8px;padding:10px 14px;background:white;border:1px solid #d4deeb;justify-content:center}.btn:hover:not(:disabled){background:#f0f5ff;color:var(--blue)}.btn.primary{background:var(--blue);color:white;border-color:var(--blue)}.btn.primary:hover:not(:disabled){background:#1749af;color:white}
.link{font-weight:600;color:var(--blue);font-size:13px}.link:hover{text-decoration:underline}.panel{background:white;border:1px solid var(--line);border-radius:14px;box-shadow:0 2px 4px #192d4c04;min-width:0}
.pill{display:inline-flex;gap:6px;font-size:12px;font-weight:600;width:fit-content;padding:4px 9px;border-radius:7px;background:#eef2f7;color:#435470;white-space:nowrap}.green{background:#e1f6ef;color:#087258}.orange{background:#fff2dc;color:#92510a}.red{background:#ffebea;color:#a63538}.blue{background:#eaf1ff;color:#2556b3}.violet{background:#f0edff;color:#6744ba}
.kpis,.charts{display:grid;gap:17px;margin-bottom:18px}.kpis{grid-template-columns:repeat(4,1fr)}.charts{grid-template-columns:1fr 1fr}.kpi{padding:19px 20px;position:relative;transition:.14s}
.kpi:hover{border-color:#9db7e8;transform:translateY(-2px)}.ico{width:40px;height:40px;border-radius:11px}.kpi .ico{position:absolute;right:18px;top:21px}.kpi b{display:block;font-size:31px;letter-spacing:-1px;margin-top:7px;line-height:1.15}.kpi span{color:var(--muted);font-weight:500;font-size:13px}.chart{padding:21px 23px 20px}.chartBody{display:flex;align-items:center;gap:6%;min-height:196px;padding-top:16px}.donut{position:relative;width:41%;max-width:182px;flex:none}.donut svg{width:100%;transform:rotate(-90deg)}.donut circle[role]{cursor:pointer}.donut circle[role]:hover{stroke-width:21}.center{position:absolute;inset:0;display:flex;justify-content:center;align-items:center;flex-direction:column;pointer-events:none}.center b{font-size:25px;letter-spacing:-1px}
.legend{flex:1;min-width:0}.legend button,.bar{width:100%;padding:9px 4px;border-radius:5px;font-size:13px}.legend button:hover,.bar:hover,.review:hover,.route:hover{background:#f3f7fe}.dot{width:10px;height:10px;border-radius:3px;display:inline-block;flex:none}.legend .flex{min-width:0}.clip{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;display:block}.bar{display:grid;grid-template-columns:94px 1fr 47px;align-items:center;gap:10px}.track{height:12px;background:#edf2f8;border-radius:4px;overflow:hidden}.track i{display:block;height:100%;border-radius:4px}.bar b{text-align:right}
.review{width:100%;padding:12px 22px;border-top:1px solid #e9eef5}.review .ico{width:32px;height:32px;border-radius:8px}.review strong{font-weight:550}.review .num{font-size:16px;font-weight:650;min-width:45px;text-align:right}.section{padding:17px 22px}
.notice{display:flex;width:100%;background:#fff5df;color:#754609;align-items:center;gap:10px;border-radius:9px;padding:12px 16px;margin-bottom:20px}
.tabs{display:flex;gap:23px;border-bottom:1px solid var(--line);margin-bottom:20px;overflow:auto}.tabs button{padding:6px 0 12px;white-space:nowrap;font-weight:600;color:var(--muted);border-bottom:3px solid transparent}.tabs .selected{color:var(--blue);border-color:var(--blue)}
.filters{padding:17px 18px;display:flex;align-items:end;flex-wrap:wrap;gap:12px}.filters label{font-size:12px;color:var(--muted);font-weight:500;display:grid;gap:5px;min-width:110px;max-width:230px}.filters .search{flex:1;min-width:190px;max-width:none}
input,select{background:white;border:1px solid #d4deeb;color:#263752;border-radius:7px;min-height:37px;padding:7px 10px;max-width:100%;min-width:0;font-size:13px;font-weight:400}.filters .link{height:37px;padding:0 3px}
.stats{padding:12px 18px;border-top:1px solid var(--line);font-size:13px}.scroll{overflow:auto}table{width:100%;border-spacing:0;font-size:13px;white-space:nowrap}td,th{text-align:left;padding:12px 15px;border-top:1px solid #e7edf5;max-width:305px;overflow:hidden;text-overflow:ellipsis}th{background:#f6f8fc;color:#506079;font-size:12px;font-weight:600}th button{font-weight:inherit}tbody tr{cursor:pointer}tbody tr:hover{background:#f3f7fe}td:first-child button{font-weight:600;color:#204e9d;max-width:100%}td small{display:block;overflow:hidden;text-overflow:ellipsis;margin-top:3px}.empty{padding:35px 18px;text-align:center;color:var(--muted)}.pager{padding:14px 18px;border-top:1px solid var(--line);font-size:13px}.pager .btn{padding:6px 9px}.summaryline{margin-bottom:18px;gap:16px}
dialog{margin:0 0 0 auto;border:none;color:inherit;padding:0;width:min(610px,100vw);height:100dvh;max-height:100dvh;max-width:100vw;box-shadow:-10px 0 55px #14274726}dialog::backdrop{background:#0b1b385c}body:has(dialog[open]){overflow:hidden}
.drawerHead{padding:19px 23px;border-bottom:1px solid var(--line);position:sticky;top:0;background:white;z-index:2}.drawerHead h2{font-size:21px;overflow-wrap:anywhere}.drawerHead .btn{padding:8px}.inside{padding:20px 23px 36px;overflow-wrap:anywhere}.inside section,.inside details{margin-top:20px}.inside h3,summary{margin-bottom:9px;font-weight:600}.inside summary{cursor:pointer;color:var(--blue)}.prop{display:grid;grid-template-columns:38% 1fr;gap:13px;padding:8px 0;border-bottom:1px solid #edf1f6;font-size:13px}.prop span:first-child{color:var(--muted)}.route{display:block;width:100%;padding:10px 12px;border:1px solid var(--line);border-radius:8px;margin:7px 0;font-size:13px}.route strong{display:block;margin-bottom:4px}.route small{display:block}.path{display:flex;align-items:center;flex-wrap:wrap;gap:5px;margin-top:7px;font-size:12px}.path span{background:#eaf2ff;color:#214891;border-radius:5px;padding:4px 7px;max-width:100%}
#menu{display:none}.demo{background:#fff2dc;color:#875214;padding:3px 8px;border-radius:6px;font-size:12px}.cool{color:var(--muted)}
@media(max-width:1170px){aside{width:198px;padding:0 9px}main{margin-left:198px}.kpi{padding:15px}.kpi .ico{position:static;margin-bottom:10px;width:32px;height:32px}.chart{padding:16px}.chartBody{gap:4%}.charts,.kpis{gap:12px}.legend button{font-size:12px}}
@media(max-width:1010px){aside{display:none}aside.open{display:flex;box-shadow:0 0 0 100vw #081a3555; width:220px}main{margin:0}#menu{display:block}.title{align-items:flex-start}#stamp{font-size:12px}}
@media(max-width:765px){.charts{grid-template-columns:1fr}.kpis{grid-template-columns:1fr 1fr}.kpi .ico{position:absolute;top:13px;right:12px}.kpi b{margin-top:12px;font-size:25px}.kpi span{font-size:12px}#content{padding:20px 14px}h1{font-size:25px}header{padding:12px 15px;flex-wrap:wrap}.title{flex-wrap:wrap;gap:15px}.review,.section{padding:12px}.review{font-size:13px}.filters label{max-width:100%;flex:1}.chartBody{min-height:170px}.legend button{gap:7px}.bar{grid-template-columns:88px 1fr 42px}#org{max-width:48vw}.kpis{gap:9px}.kpi{padding:14px}.stats,.pager{flex-wrap:wrap}.inside,.drawerHead{padding:15px}.demo{font-size:10px}}
@media(max-width:465px){.kpi .ico{position:static}.title p{font-size:13px}.review .ico{display:none}.chart{padding:14px}.center b{font-size:20px}.legend .flex{gap:5px}.filters .search{min-width:100%}}
.overview{margin-bottom:18px;overflow:hidden}.overview .section{gap:12px}.overview .section .flex{gap:20px}.overview .link h2{color:#162946}
.buckets{display:grid;grid-template-columns:repeat(4,1fr);border-top:1px solid var(--line)}
.bucket{padding:15px 19px;display:grid;grid-template-columns:32px 1fr;grid-template-rows:auto auto auto;column-gap:10px;align-content:start;font-size:13px;color:var(--muted);border-right:1px solid var(--line)}
.bucket:last-child{border-right:none}.bucket:hover{background:#f5f8fe}.bucket strong{color:#1a2e49;font-size:14px;font-weight:600}.bucket .ico{grid-row:1/4;width:32px;height:32px;border-radius:8px}.bucket b{font-size:18px;color:#182942}.bucket small{font-size:11px}.overview .link:hover h2{color:var(--blue)}
@media(max-width:1200px){.bucket{padding:13px 10px;column-gap:7px}.bucket strong{font-size:13px}}
@media(max-width:850px){.buckets{grid-template-columns:1fr 1fr}.bucket{border-bottom:1px solid var(--line)}}
@media(max-width:490px){.bucket{grid-template-columns:1fr;padding:12px}.bucket .ico{grid-row:auto;margin-bottom:6px}}
</style>
</head>
<body>
<aside id="side">
<div class="brand"><svg viewBox="0 0 40 42" width="36" height="39" fill="none" stroke-linejoin="round" stroke-width="4"><path d="M20 4 36 13 20 22 4 13Z" stroke="#64e2cf"/><path d="M4 21 20 30 36 21" stroke="#59baff"/><path d="M4 29 20 38 36 29" stroke="#6187ff"/></svg><div><b>Azure DevOps</b><small>Control de accesos</small></div></div>
<nav id="nav" aria-label="Secciones"></nav><footer><div class="flex" id="local"></div></footer>
</aside>
<main><header class="spread"><div class="flex"><button id="menu" aria-label="Abrir menú"></button><span id="building"></span><b id="org"></b><span id="demo"></span></div><div class="flex wrap"><span id="stamp"></span><button id="coverage"></button></div></header>
<div id="content"><div class="empty">Preparando inventario local…</div></div></main>
<dialog id="drawer" aria-labelledby="drawerTitle"></dialog>
<!--DATA-->
<script>
"use strict";
const $=id=>document.getElementById(id), main=$('content'), drawer=$('drawer');
const meta=JSON.parse($('meta').textContent), data={}, columns={}, jobs={};
const fmt=n=>Number(n).toLocaleString('es-MX');
const esc=v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'","&#39;");
const norm=v=>String(v??'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
const paths=[
'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
'M16 21v-2a5 5 0 00-5-5H7a5 5 0 00-5 5v2 M13 7a4 4 0 11-8 0 4 4 0 018 0 M17 4a4 4 0 010 7 M18 14q4 1 4 6',
'M3 6a2 2 0 012-2h5l3 3h6a2 2 0 012 2v9a2 2 0 01-2 2H5a2 2 0 01-2-2z M3 10h18',
'M9 3h6v6H9z M2 15h6v6H2z M16 15h6v6h-6z M12 9v3 M5 15v-3h14v3',
'M2 5h20v14H2z M2 10h20 M6 15h4',
'M4 7h16v13H4z M12 7V3 M10 3h4 M1 12v4 M23 12v4 M9 12v2 M15 12v2',
'M12 2l9 4v6q-1 7-9 10-8-3-9-10V6z M8 12l3 3 5-6',
'M12 3L2 21h20z M12 9v5 M12 17v.3',
'M5 4h4v3h6V4h4v17H5z M9 4V2h6v2 M9 14l2 2 5-6',
'M9 6l6 6-6 6','M5 12h14 M13 6l6 6-6 6','M6 6l12 12 M18 6L6 18',
'M12 3v12 M7 10l5 5 5-5 M4 16v5h16v-5',
'M3 6h18 M3 12h18 M3 18h18',
'M4 21V3h11v18 M15 9h5v12 M2 21h20 M8 7h3 M8 11h3 M8 15h3',
'M5 10h14v11H5z M8 10V7a4 4 0 018 0v3 M12 14v3',
'M21 12a9 9 0 11-18 0 9 9 0 0118 0 M12 7v5l3 2',
'M4 12l5 5L20 6','M19 12H5 M11 6l-6 6 6 6'
];
const icon=(i,size=18)=>`<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[i]}"/></svg>`;
async function unpack(n){
  const el=$('data'+n), rows=[], keys=meta.keys[n];
  columns[n]=keys;
  for(const chunk of el.textContent.trim().split(/\s+/)){
    if(!chunk) continue;
    const raw=Uint8Array.from(atob(chunk),c=>c.charCodeAt(0));
    const stream=new Blob([raw]).stream().pipeThrough(new DecompressionStream('gzip'));
    for(const values of await new Response(stream).json()){
      const r={};
      keys.forEach((k,i)=>r[k]=values[i]);
      rows.push(r);
    }
  }
  el.remove();
  data[n]=rows;
}
const load=n=>jobs[n]??=unpack(n);
const sections=['Resumen','Usuarios','Proyectos','Grupos','Licencias','Identidades de servicio','Permisos','Hallazgos','Certificación'];
const labels={name:'Nombre',project:'Proyecto',project_id:'Proyecto',user_id:'ID de usuario',group:'Grupo',role:'Rol',group_id:'ID de grupo',origin:'Origen',classification:'Clasificación',scope:'Ámbito',state:'Estado',visibility:'Visibilidad',description:'Descripción',kind:'Tipo',email:'Correo',upn:'UPN',ado_status:'Estado en Azure DevOps',entra_status:'Estado en Entra',inactive_days:'Días sin acceso',license:'Licencia',license_assignment:'Asignación de licencia',last_org_access_utc:'Último acceso org.',created_utc:'Fecha de alta',last_update_utc:'Actualización',principal_name:'Nombre principal',member_name:'Miembro',member_kind:'Tipo de miembro',membership:'Membresía',path:'Ruta',depth:'Niveles',requires_ms_graph:'Conciliar en Entra',resolution:'Resolución',role_name:'Rol asignado',status:'Estado',rule_id:'ID de regla',rule_ids:'Reglas',action:'Acción',subject_name:'Titular',explicit:'Explícito',inherited:'Heredado',effective_reported:'Efectivo reportado',resource_token:'Recurso',priority:'Prioritaria',category:'Categoría',code:'Motivo',subject:'Sujeto',related:'Relacionado',detail:'Detalle',evidence:'Evidencia',assignment_source:'Origen del acceso',project_inheritance:'Herencia en proyecto',licensing_source:'Fuente de licencia',last_executed_utc:'Última ejecución',origin_id:'ID de origen',application_id:'ID de aplicación',domain:'Dominio',member_descriptor:'Descriptor de miembro',group_descriptor:'Grupo destino',identity_id:'ID de identidad',project_ids:'IDs de proyectos',_users:'Usuarios',_groups:'Grupos',_admins:'Posibles admins.',_members:'Miembros directos',_activity:'Último acceso',_review:'Revisión',_projects:'Proyectos',_routes:'Evidencias',_user:'Usuario',_target:'Grupo',_from:'Miembro',_owner:'Titular'};
const title=k=>labels[k]||k.replaceAll('_',' ').replace(/^./,x=>x.toUpperCase());
const textMap={active:'Activo',pending:'Pendiente',pendingDisabled:'Pendiente deshabilitado',disabled:'Deshabilitado',deleted:'Eliminado',expired:'Vencido',True:'Sí',False:'No',wellFormed:'Creado',private:'Privado',public:'Público',groupRule:'Regla de grupo',unknown:'Desconocido',user:'Usuario',group:'Grupo',entra:'Microsoft Entra',organizacion:'Organización',directa:'Directa',indirecta:'Indirecta',entitlement:'Asignación',membresia:'Membresía',no_determinada:'Sin determinar',conciliar_entra:'Conciliar en Entra',ruta_visible:'Ruta visible',sin_acl_visibles:'Sin ACL visibles',membresia_administrativa_probable:'Posible membresía administrativa',licencia_sin_proyecto_visible:'Licencia sin proyecto visible',pendiente_activacion:'Pendiente sin acceso registrado',membresia_directa:'Membresía directa',consulta_incompleta:'Consulta incompleta',cobertura_parcial:'Cobertura parcial',candidato_a_revision:'Candidato a revisión',rol_administrativo:'Rol administrativo',inactividad:'Inactividad',origen_desconocido:'Origen desconocido',no_consultado:'Sin consultar',reportado_sin_ruta:'Reportado sin ruta',service_principal:'Service Principal',build_service:'Build Service',service:'Servicio',probable_service:'Servicio probable'};
labels.activity_review='Estado y actividad';
Object.assign(textMap,{pendiente_con_acceso:'Pendiente con acceso registrado',
 deshabilitado:'Deshabilitado',activo_con_acceso:'Activo con acceso reciente',
 activo_sin_acceso_reciente:'Activo sin acceso reciente',sin_informacion_suficiente:'Información insuficiente',
 fecha_acceso_invalida:'Fecha de acceso inválida'});
const display=v=>Object.hasOwn(textMap,v)?textMap[v]:String(v).replaceAll('_',' ').replace(/^./,x=>x.toUpperCase());
Object.assign(labels,{normalized_role:'Rol estándar',project_resolution:'Estado por proyecto'});
Object.assign(textMap,{conciliado:'Conciliado',asignacion_sin_ruta:'Asignación sin ruta',
 asignacion_no_heredada:'Asignación no heredada',proyecto_sin_identificar:'Proyecto sin identificar',
 cobertura_insuficiente:'Cobertura insuficiente',conciliar_acceso_entra:'Confirmar acceso en Entra',
 projectReader:'Readers',projectContributor:'Contributors',projectAdministrator:'Project Administrators'});
const reasons={
 conciliado:'La asignación coincide con una ruta visible de la misma cuenta, proyecto y rol.',
 ruta_visible:'Existe una ruta de membresía observada en Azure DevOps Graph.',
 conciliar_entra:'La ruta pasa por Entra. Falta confirmar la membresía interna en Microsoft Graph.',
 asignacion_no_heredada:'Azure DevOps la reporta como no heredada. No se presupone una ruta de grupo.',
 asignacion_sin_ruta:'Hay una asignación sin una ruta compatible identificada. Consulta el motivo en Hallazgos.',
 proyecto_sin_identificar:'Falta el ID del proyecto. El nombre por sí solo no permite conciliarlo.',
 cobertura_insuficiente:'Faltan datos para verificar la relación. Revisa la cobertura y los identificadores.'
};
labels.requires_review='Requiere revisión';
Object.assign(textMap,{informativo:'Informativo',riesgos_acceso:'Riesgos de acceso',revision_accesos:'Revisión de accesos',
 optimizacion:'Optimización',informacion_calidad:'Información y calidad de datos',
 grupo_sin_miembros_visibles:'Grupo sin miembros visibles',permiso_individual_sensible:'Permiso individual sensible',
 identidad_acl_sin_resolver:'Identidad de ACL sin resolver',conciliar_grupo_entra:'Validar grupo en Entra',
 membresia_duplicada:'Membresía duplicada',licencia_sin_proyecto_visible:'Licencia sin proyecto visible'});
const enums='ado_status activity_review entra_status classification scope state visibility kind member_kind membership requires_ms_graph resolution project_resolution normalized_role status priority requires_review category code evidence license_assignment assignment_source'.split(' ');
const nice=(k,v)=>v==null||v===''?'Sin dato':enums.includes(k)?display(v):k.endsWith('_utc')?v.slice(0,10):String(v);
const dates=v=>v?new Date(v).toLocaleString('es-MX',{timeZone:'UTC',day:'2-digit',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit',hour12:false})+' UTC':'—';
const key=r=>r.descriptor||'id:'+r.user_id;
const projectKey=r=>r.project_id||(r.member_descriptor?groups.get(r.group_descriptor)?.project_id:'')||(r.project?'nombre:'+r.project:'');
const distinct=(rows,fn)=>new Set(rows.map(fn).filter(Boolean)).size;
const people=new Map(), groups=new Map(), projects=new Map(), identities=new Map(), review=new Map();
function index(map,k,v){if(!map.has(k))map.set(k,[]);map.get(k).push(v)}
const byProject=new Map(), byUser=new Map(), memberOf=new Map(), members=new Map(), projectGroups=new Map();
const admins=new Set(['membresia_administrativa_probable','rol_administrativo']);
const ageBands=[...new Set([30,60,meta.days].filter(n=>n<=meta.days))].sort((a,b)=>a-b);
const bands=ageBands.map((n,i)=>(i?ageBands[i-1]+1:0)+(n?'–'+n:'')+' días').concat(['Más de '+meta.days,'Sin fecha']);
function prepare(){
  for(const p of data[2])projects.set(p.project_id,p);
  for(const g of data[3]){
    groups.set(g.descriptor,g);
    if(g.project_id)index(projectGroups,g.project_id,g);
  }
  for(const r of data[1])people.set(key(r),r);
  for(const [n,rows] of [[1,data[1]],[3,data[3]],[7,data[7]]])for(const r of rows){
    for(const id of [r.descriptor,r.user_id,r.group_id,r.identity_id,n===1?key(r):null])if(id)identities.set(id,[n,r]);
  }
  for(const r of data[4]){index(memberOf,r.member_descriptor,r);index(members,r.group_descriptor,r)}
  for(const r of data[5]){index(byUser,key(r),r);if(projectKey(r))index(byProject,projectKey(r),r)}
  // Orden inicial del panel. El CSV completo conserva el orden de extracción.
  data[9].sort((a,b)=>reviewOrder(a)-reviewOrder(b));
  for(const r of data[9]){
    index(review,r.subject,r);
    if(r.code==='identidad_sin_resolver'&&r.subject)index(review,'id:'+r.subject,r);
  }
  for(const r of data[1]){
    const k=key(r), i=ageBands.findIndex(n=>Number(r.inactive_days)<=n);
    r._activity=r.inactive_days===''?'Sin fecha':bands[i<0?ageBands.length:i];
    r._projects=distinct(byUser.get(k)||[],projectKey);
  }
  for(const p of data[2]){
    const a=byProject.get(p.project_id)||[];
    p._groups=projectGroups.get(p.project_id)?.length||0;
    p._users=distinct(a,key);
    p._admins=distinct(a.filter(isAdmin),key);
  }
  const failed=new Set(data[9].filter(f=>f.code==='consulta_incompleta'&&f.subject==='Membresías').map(f=>f.related));
  for(const g of data[3])g._members=failed.has(g.descriptor)?'Sin confirmar':distinct((members.get(g.descriptor)||[]).filter(r=>r.membership==='directa'),r=>r.member_descriptor);
}
function isAdmin(r){
  return r.role==='projectAdministrator'||(review.get(key(r))||[]).some(f=>f.code==='membresia_administrativa_probable'&&r.group_descriptor&&f.related===r.group_descriptor);
}
const revTypes=['Inactividad','Pendiente sin acceso registrado','Pendiente con acceso registrado','Licencia sin proyecto visible','Posible administración'];
function matchReview(r,value){
  const v=review.get(key(r))||[];
  return [()=>Number(r.inactive_days)>meta.days,()=>r.activity_review==='pendiente_activacion',()=>r.activity_review==='pendiente_con_acceso',
          ()=>v.some(f=>f.code==='licencia_sin_proyecto_visible'),()=>v.some(f=>admins.has(f.code))][revTypes.indexOf(value)]();
}
const jump=(view,filter={})=>`data-view="${view}" data-filter="${esc(JSON.stringify(filter))}"`;
const kpi=(id,n,tone,label)=>`<button class="panel kpi" ${jump(id)}><div class="ico ${tone}">${icon(id,21)}</div><span>${label}</span><b>${fmt(n)}</b></button>`;
const findingTypes=[
 ['riesgos_acceso','Riesgos de acceso','red',6],
 ['revision_accesos','Revisión de accesos','orange',8],
 ['optimizacion','Optimización','violet',4],
 ['informacion_calidad','Información y calidad de datos','blue',3]
];
const attention=r=>r.requires_review==='True';
const queue={requires_review:'True'};
function reviewOrder(r){
 if(!attention(r))return r.classification==='cobertura_parcial'?5:6;
 if(r.category!=='riesgos_acceso')return findingTypes.findIndex(t=>t[0]===r.category)+1;
 const person=people.get(r.subject);
 return person&&(person.meta_type.toLowerCase()==='guest'||Number(person.inactive_days)>meta.days)?0:1;
}
function findingsPanel(){
 const total=data[9].filter(attention).length;
 const cards=findingTypes.map(([category,label,tone,i])=>{
   const records=data[9].filter(r=>r.category===category);
   const count=records.filter(attention).length;
   return `<button class="bucket" ${jump(7,{category})}>
     <span class="ico ${tone}">${icon(i,17)}</span><strong>${label}</strong>
     <span><b>${fmt(count)}</b> para revisar</span>
     ${records.length>count?`<small>${fmt(records.length-count)} registros adicionales</small>`:''}
   </button>`;
 }).join('');
 return `<section class="panel overview">
   <div class="spread wrap section"><button class="link" ${jump(7,queue)}><h2>Requieren revisión · ${fmt(total)}</h2>${icon(10,16)}</button>
   <div class="flex wrap"><button class="link" ${jump(7,{classification:'informativo'})}>Informativos · ${fmt(data[9].filter(f=>f.classification==='informativo').length)}</button>
   <button class="link" ${jump(7)}>Todos · ${fmt(data[9].length)}</button></div></div>
   <div class="buckets">${cards}</div></section>`;
}
function home(){
 const users=data[1], dist=new Map();
 for(const r of users)dist.set(r.license,(dist.get(r.license)||0)+1);
 const colors=['#3166de','#169e9c','#9171e5','#efab43','#d76782','#6795b5','#60768d'];
 let offset=0, arcs='',legend='';
 [...dist].sort((a,b)=>b[1]-a[1]).forEach(([label,n],i)=>{
   const pct=n/users.length*100, c=colors[i%colors.length], target=jump(4,{license:label});
   const txt=esc(label||'Sin dato');
   arcs+=`<circle role="button" tabindex="0" aria-label="${txt}" cx="60" cy="60" r="48" stroke="${c}" fill="none" pathLength="100" stroke-width="17" stroke-dasharray="${dist.size>1?pct-Math.min(pct*.1,.55):100} 100" stroke-dashoffset="${-offset}" ${target}><title>${txt} · ${fmt(n)}</title></circle>`;
   offset+=pct;
   legend+=`<button class="spread" ${target} title="${txt}"><span class="flex"><i class="dot" style="background:${c}"></i><span class="clip">${txt}</span></span><b>${fmt(n)}</b></button>`;
 });
 const counts=bands.map(b=>users.filter(r=>r._activity===b).length);
 const bars=bands.map((b,i)=>`<button class="bar" ${jump(1,{_activity:b})}><span>${b}</span><span class="track"><i style="width:${100*counts[i]/Math.max(...counts,1)}%;background:${i===bands.length-1?'#9aaac0':i===bands.length-2?'#e47c54':'#4275db'}"></i></span><b>${fmt(counts[i])}</b></button>`).join('');
 const items=revTypes.map((name,i)=>`<button class="spread review" ${jump(1,{_review:name})}><span class="flex"><span class="ico ${['orange','blue','orange','violet','green'][i]}">${icon([16,1,7,4,6][i],17)}</span><strong>${['Sin acceso por más de '+meta.days+' días','Pendientes sin acceso registrado','Pendientes con acceso registrado','Con licencia y sin proyecto visible','Con rol o membresía administrativa probable'][i]}</strong></span><span class="flex"><span class="num">${fmt(users.filter(r=>matchReview(r,name)).length)}</span>${icon(9,16)}</span></button>`).join('');
 main.innerHTML=`<div class="spread title"><div><h1>Resumen general</h1><p>Inventario de accesos de la organización</p></div><button class="btn primary" ${jump(81)}>Revisar por proyecto ${icon(10,17)}</button></div>
 ${gaps?`<button class="notice" ${jump(7,{classification:'cobertura_parcial'})}>${icon(7)} Cobertura parcial · ${fmt(gaps)} incidencias de extracción. Revisar consultas ${icon(10)}</button>`:''}
 <div class="kpis">${kpi(1,users.length,'blue','Usuarios')}${kpi(2,data[2].length,'green','Proyectos')}${kpi(3,data[3].length,'violet','Grupos')}${kpi(5,data[7].length,'orange','Servicios')}</div>
 ${findingsPanel()}
 <div class="charts"><section class="panel chart"><div class="spread"><h2>Distribución de licencias</h2><button class="link" ${jump(4)} aria-label="Ver licencias">${icon(10)}</button></div><p class="sub">Por tipo de licencia de usuario</p>
 <div class="chartBody"><div class="donut"><svg viewBox="0 0 120 120"><circle cx="60" cy="60" r="48" fill="none" stroke="#edf2f8" stroke-width="17"/>${arcs}</svg><div class="center"><b>${fmt(users.length)}</b><small>Usuarios</small></div></div><div class="legend">${legend||'Sin datos visibles'}</div></div></section>
 <section class="panel chart"><div class="spread"><h2>Último acceso</h2><button class="link" ${jump(1)} aria-label="Ver actividad">${icon(10)}</button></div><p class="sub">Días desde el acceso a la organización</p><div class="chartBody"><div style="width:100%">${bars}</div></div></section></div>
 <section class="panel"><div class="spread section"><h2>Indicadores de usuarios</h2><button class="link" ${jump(7,queue)}>Ver casos para revisión ${icon(10,16)}</button></div>${items}</section>`;
}
// Vista: sección activa, tabla de origen, columnas visibles y filtros.
const views={
 1:[1,1,'Usuarios','Busca por nombre, correo, UPN o identificador. Selecciona una cuenta para abrir su ficha.','name ado_status activity_review last_org_access_utc inactive_days license _projects','ado_status activity_review license _activity _review'],
 2:[2,2,'Proyectos','Conteos de usuarios únicos por proyecto según las evidencias visibles.','project visibility state _users _groups _admins last_update_utc','visibility state'],
 3:[3,3,'Grupos','La clasificación de grupos locales por nombre es orientativa.','name project scope classification _members requires_ms_graph','project_id scope classification'],
 31:[3,4,'Grupos','Selecciona una relación para recorrer los grupos que la componen.','member_name group member_kind membership depth resolution','_target member_kind membership resolution'],
 4:[4,1,'Licencias','Consulta las asignaciones y las cuentas que requieren revisión.','name license license_assignment licensing_source _projects inactive_days','license license_assignment _review'],
 41:[4,6,'Licencias','Una regla puede aparecer en varios proyectos. Valida su estado de aplicación.','group license project role_name status last_executed_utc','project_id status license'],
 5:[5,7,'Identidades de servicio','Las identidades administradas requieren confirmación en Microsoft Entra ID.','name kind origin application_id license last_org_access_utc','kind origin'],
 6:[6,8,'Permisos','Cada fila corresponde a una acción y una entrada de ACL. Solo se muestran los efectivos reportados.','subject_name category action explicit inherited effective_reported resource_token','category priority action explicit inherited effective_reported'],
 7:[7,9,'Hallazgos','Los conteos son registros de la extracción. Selecciona una categoría para consultar todos sus registros.','code subject category related detail','category requires_review classification code'],
 8:[8,5,'Certificación por proyecto','Una fila por evidencia. La fecha corresponde al acceso a la organización.','name project group evidence resolution membership license last_org_access_utc','project_id normalized_role evidence resolution membership'],
 81:[8,5,'Certificación por proyecto','Una fila por cuenta y proyecto. Selecciona la cuenta para comparar asignaciones y rutas.','name project project_resolution _routes _admin license last_org_access_utc','project_id project_resolution license _admin']
};
labels._admin='Posible administración';
const tabs={3:[[3,'Grupos'],[31,'Membresías']],4:[[4,'Asignaciones'],[41,'Reglas de grupo']],8:[[81,'Usuarios por proyecto'],[8,'Evidencias']]};
const named=id=>identities.get(id)?.[1]?.name||projects.get(id)?.project||id;
const value=(r,k)=>k==='_target'?r.group_descriptor:k==='_from'?r.member_descriptor:k==='_user'?key(r):k==='_owner'?r.descriptor:k==='project_id'?projectKey(r):r[k];
function show(k,v){
 if(!v && v!==0)return 'Sin dato';
 if(k==='project_id')return projects.get(v)?.project||String(v).replace(/^nombre:/,'');
 if(['_user','_target','_from','_owner'].includes(k))return named(v);
 if(['subject','related'].includes(k))return named(v);
 return nice(k,v);
}
function consolidate(){
 const result=new Map();
 for(const r of data[5]){
   const id=JSON.stringify([key(r),projectKey(r)]);
   if(!result.has(id))result.set(id,{user_id:r.user_id,descriptor:r.descriptor,name:r.name,email:r.email,project_id:r.project_id,project:r.project,project_resolution:r.project_resolution,license:r.license,last_org_access_utc:r.last_org_access_utc,_routes:0,_admin:'Sin indicio'});
   const item=result.get(id);
   item._routes++;
   if(isAdmin(r))item._admin='Revisar';
 }
 return [...result.values()];
}
let state, trail=[], visible=[], source=[], gaps=0, tickets=0, consolidated, timer;
const size=30;
function menu(id){
 const group=views[id]?.[0]||0;
 $('nav').innerHTML=sections.map((name,i)=>(i===1?'<div class="label">INVENTARIO</div>':i===6?'<div class="label">REVISIÓN</div>':'')+
 `<button class="nav ${i===group?'active':''}" ${jump(i===8?81:i,i===7?queue:{})} ${i===group?'aria-current="page"':''}>${icon(i)}${name}</button>`).join('');
 $('side').classList.remove('open');
}
function failure(error){
 main.innerHTML='<div class="panel empty">No se pudo cargar el informe local. Abre el archivo completo en una versión reciente de Edge o Chrome.</div>';
 console.error(error);
}
async function go(id,filters={},restore=null){
 const ticket=++tickets;
 clearTimeout(timer);
 if(drawer.open)drawer.close();
 if(state&&!restore){trail.push({...state,y:scrollY});if(trail.length>30)trail.shift()}
 state=restore||{id,filters,q:'',page:0,sort:'',dir:1};
 menu(id);window.scrollTo(0,0);
 try{
   if(!id){home();return}
   const [section,n,name,desc,cols,fields]=views[id];
   if(!data[n]){
     main.innerHTML='<div class="empty">Abriendo datos locales…</div>';
     await load(n);
     if(ticket!==tickets)return;
   }
   source=id===81?(consolidated??=consolidate()):data[n];
   const allFields=[...new Set(fields.split(' ').concat(Object.keys(state.filters)))];
   // Las pestañas leen los filtros vigentes en el momento de hacer clic.
   const choices=allFields.map(k=>{
     let opts=k==='_review'?revTypes:k==='_activity'?bands:[...new Set(source.map(r=>value(r,k)))];
     if(k==='_activity'||k==='_review')opts=opts.slice();
     else if(k==='project_id')opts=[...new Set([...projects.keys(),...opts])];
     if(Object.hasOwn(state.filters,k)&&!opts.includes(state.filters[k]))opts.push(state.filters[k]);
     if(!['_review','_activity'].includes(k))opts.sort((a,b)=>String(show(k,a)).localeCompare(String(show(k,b)),'es'));
     return `<label>${title(k)}<select data-field="${k}"><option value="">Todos</option>${opts.map(v=>`<option value="${esc(JSON.stringify(v))}" ${state.filters[k]===v?'selected':''}>${esc(show(k,v))}</option>`).join('')}</select></label>`;
   }).join('');
   main.innerHTML=`<div class="spread title"><div><h1>${name}</h1><p>${desc}</p></div>${trail.length?`<button class="btn" id="back">${icon(18,16)} Volver</button>`:''}</div>
   ${id===7?findingsPanel():''}
   ${tabs[section]?`<div class="tabs">${tabs[section].map(([v,t])=>`<button ${jump(v)} class="${v===id?'selected':''}">${t}</button>`).join('')}</div>`:''}
   <div class="panel"><div class="filters"><label class="search">Buscar<input type="search" id="query" autocomplete="off" placeholder="Buscar en esta vista…" value="${esc(state.q)}"></label>${choices}<button class="link" id="clear">Limpiar</button></div>
   <div class="stats spread"><span id="count" aria-live="polite"></span><button class="btn primary" id="export">${icon(12,16)} Exportar CSV</button></div><div class="scroll"><table><thead id="head"></thead><tbody id="rows"></tbody></table></div><div id="pages" class="pager spread"></div></div>`;
   if($('back'))$('back').onclick=()=>{const prev=trail.pop();go(prev.id,{},prev)};
   $('clear').onclick=()=>{state.q='';state.filters={};state.page=0;go(id,{},state)};
   $('query').oninput=e=>{state.q=e.target.value;state.page=0;clearTimeout(timer);timer=setTimeout(filterRows,130)};
   main.querySelectorAll('select').forEach(el=>el.onchange=()=>{
     if(!el.value)delete state.filters[el.dataset.field];
     else state.filters[el.dataset.field]=JSON.parse(el.value);
     state.page=0;filterRows();
   });
   $('export').onclick=download;
   filterRows();
 }catch(e){failure(e)}
 finally{if(restore&&ticket===tickets)window.scrollTo(0,restore.y||0)}
}
function filterRows(){
 const q=norm(state.q.trim()), fields=Object.entries(state.filters);
 visible=source.filter(r=>fields.every(([k,v])=>k==='_review'?matchReview(r,v):value(r,k)===v)&&
  (!q||norm(Object.values(r).join(' ')).includes(q)||views[state.id][4].split(' ').some(k=>norm(show(k,r[k])).includes(q))));
 if(state.sort){
   const k=state.sort, cmp=new Intl.Collator('es',{numeric:true,sensitivity:'base'});
   visible.sort((a,b)=>state.dir*cmp.compare(['subject','related'].includes(k)?named(a[k]):a[k],['subject','related'].includes(k)?named(b[k]):b[k]));
 }
 const cert=views[state.id][0]===8;
 const label=(n,one,many)=>fmt(n)+' '+(n===1?one:many);
 $('count').textContent=(cert?label(distinct(visible,key),'usuario único','usuarios únicos')+' · ':'')+(state.id===8?label(visible.length,'evidencia','evidencias'):label(visible.length,'fila','filas'))+' de '+fmt(source.length);
 $('export').disabled=!visible.length;
 page();
}
const pills='ado_status activity_review membership category classification effective_reported explicit inherited resolution project_resolution state _admin'.split(' ');
function cell(r,k,i){
 const raw=r[k], fallback={name:r.email||r.principal_name||r.descriptor||r.user_id,subject_name:r.acl_descriptor,member_name:r.member_descriptor,project:r.project_id,group:r.group_descriptor||r.role};
 const v=raw??'', txt=esc(v===''?fallback[k]||'—':show(k,v));
 const sub=k==='code'?display(r.classification):k==='name'?r.email||r.upn:k==='project'&&state.id===2?r.description:k==='group'&&state.id===31?r.project:'';
 const tone=['active','activo_con_acceso','Allow','wellFormed','ruta_visible','directa','conciliado'].includes(v)?'green':['riesgos_acceso','Deny','deshabilitado','disabled','cobertura_parcial','proyecto_sin_identificar','asignacion_sin_ruta'].includes(v)?'red':['revision_accesos','pending','pendiente_con_acceso','activo_sin_acceso_reciente','pendingDisabled','Revisar','conciliar_entra','cobertura_insuficiente'].includes(v)?'orange':['indirecta','asignacion_no_heredada','optimizacion'].includes(v)?'violet':['informativo','informacion_calidad'].includes(v)?'blue':'';
 const body=i===0?`<button class="clip">${txt}</button>`:pills.includes(k)?`<span class="pill ${tone}">${txt}</span>`:k==='inactive_days'&&+v>meta.days?`<span class="pill orange">${txt}</span>`:txt;
 return `<td title="${esc((k==='resolution'||k==='project_resolution')&&reasons[v]||raw)}">${body}${sub?`<small>${esc(sub)}</small>`:''}</td>`;
}
function page(){
 const cols=views[state.id][4].split(' '), start=state.page*size, last=Math.max(1,Math.ceil(visible.length/size));
 $('head').innerHTML='<tr>'+cols.map(k=>`<th><button data-sort="${k}">${title(k)} ${k===state.sort?(state.dir===1?'↑':'↓'):'↕'}</button></th>`).join('')+'<th></th></tr>';
 $('rows').innerHTML=visible.slice(start,start+size).map((r,i)=>`<tr data-row="${start+i}">${cols.map((k,j)=>cell(r,k,j)).join('')}<td>${icon(9,15)}</td></tr>`).join('')||`<tr><td colspan="${cols.length+1}" class="empty">${source.length?'Sin coincidencias. Prueba otros filtros.':'Sin datos visibles. Consulta la cobertura en Hallazgos.'}</td></tr>`;
 $('pages').innerHTML=`<span>Página ${state.page+1} de ${fmt(last)}</span><div class="flex"><button class="btn" id="prev" ${!start?'disabled':''}>Anterior</button><button class="btn" id="next" ${state.page+1>=last?'disabled':''}>Siguiente</button></div>`;
 for(const [id,inc] of [['prev',-1],['next',1]])$(id).onclick=()=>{state.page+=inc;page();$('head').scrollIntoView({block:'start'})};
}
function download(){
 clearTimeout(timer);filterRows();
 if(!visible.length)return;
 const n=views[state.id][1], keys=state.id===81?Object.keys(visible[0]):columns[n];
 const quote=v=>'"'+String(v??'').replaceAll('"','""')+'"';
 const line=row=>row.map(quote).join(',')+'\r\n';
 const chunks=['\ufeff',line([...keys,'organization','extracted_utc'])];
 for(let i=0;i<visible.length;i+=2000)chunks.push(visible.slice(i,i+2000).map(r=>line([...keys.map(k=>r[k]),meta.org,meta.utc])).join(''));
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob(chunks,{type:'text/csv;charset=utf-8'}));
 a.download=(state.id===81?'usuarios_por_proyecto':meta.files[n])+'_filtrado.csv';
 a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
}
function route(path){
 if(!path)return '';
 return '<div class="path">'+path.split(' > ').map(id=>`<span title="${esc(id)}">${esc(named(id))}</span>`).join(' → ')+'</div>';
}
const prop=(label,v)=>`<div class="prop"><span>${esc(label)}</span><span>${esc(v===''||v==null?'—':v)}</span></div>`;
function block(label,rows,line,id,filter){
 return `<section><div class="spread"><h3>${esc(label)} · ${fmt(rows.length)}</h3>${id?`<button class="link" ${jump(id,filter)}>Ver todo ${icon(10,15)}</button>`:''}</div>${rows.slice(0,6).map(r=>`<div class="route">${line(r)}</div>`).join('')||'<small>Sin registros visibles</small>'}${rows.length>6?`<small>Mostrando 6 de ${fmt(rows.length)}</small>`:''}</section>`;
}
const linkTo=(id,filter,label)=>`<button class="link" ${jump(id,filter)}>${esc(label)} ${icon(10,15)}</button>`;
function accessLine(a){
 const source=a.evidence==='entitlement'?'Asignación de Azure DevOps':'Membresía '+a.membership;
 return `<strong>${esc(a.project||a.project_id||'Proyecto sin identificar')} · ${esc(a.group||a.role||'Sin grupo informado')}</strong><small>${esc(source)} · ${esc(display(a.resolution))}</small>`+
  (a.evidence==='entitlement'&&a.matched_group_descriptor?prop('Grupo compatible',named(a.matched_group_descriptor)):'')+route(a.path);
}
const relation=m=>`<small>${esc(display(m.membership))} · ${esc(display(m.resolution))}</small>${route(m.path)}`;
function inspect(n,r){
 const id=key(r);
 const heading=({1:r.name||r.email,2:r.project,3:r.name,4:'Ruta de membresía',5:r.name||r.email,6:r.group,7:r.name,8:r.action_display||r.action,9:display(r.code)})[n]||'Detalle';
 let body='';
 if(n===1||n===7){
   body+=`<div class="flex wrap"><span class="pill blue">${esc(r.license||'Licencia sin dato')}</span><span class="pill">${esc(nice('ado_status',r.ado_status))}</span></div>`+
     prop('Correo',r.email)+prop('Nombre principal',r.principal_name)+prop('Origen de licencia',nice('license_assignment',r.license_assignment))+prop('Último acceso a la organización',dates(r.last_org_access_utc));
   if(n===1){
     body+=prop('Estado y actividad',display(r.activity_review));
     if(r.activity_review==='pendiente_con_acceso')body+='<p class="notice">Azure DevOps registra acceso a la organización aunque el estado figure como pendiente. La fecha puede reflejar uso indirecto.</p>';
     if(r.activity_review==='pendiente_activacion')body+='<p>La API no informa una fecha de acceso. Verifica la identidad antes de tomar decisiones.</p>';
     body+=prop('Días sin acceso',r.inactive_days)+prop('Estado en Entra','Sin consultar');
     body+=block('Accesos por proyecto',byUser.get(id)||[],accessLine,8,{_user:id});
   }
   if(r.descriptor)body+=block('Rutas de membresía',memberOf.get(id)||[],relation,31,{_from:id});
   const findings=(review.get(id)||[]).filter(attention);
   if(findings.length)body+=block('Para revisar',findings,f=>`<strong>${esc(display(f.code))}</strong>${esc(named(f.related))}${f.detail.includes(' > ')?route(f.detail):`<small>${esc(f.detail)}</small>`}`,7,{subject:id,...queue});
 }
 if(n===2){
   const rows=byProject.get(r.project_id)||[];
   body+=`<div class="flex wrap">${linkTo(81,{project_id:r.project_id},'Revisar usuarios')}${linkTo(3,{project_id:r.project_id},'Ver grupos')}</div>`;
   body+=prop('Usuarios únicos',r._users)+prop('Grupos visibles',r._groups)+prop('Posibles administradores',r._admins);
   body+=block('Evidencias de acceso',rows,a=>`<strong>${esc(a.name||a.email||a.descriptor)}</strong>${accessLine(a)}`,8,{project_id:r.project_id});
 }
 if(n===3){
   body+=prop('Ámbito',r.scope)+prop('Proyecto',r.project)+prop('Miembros directos visibles',r._members);
   if(r.requires_ms_graph==='True')body+='<p>La membresía de Entra requiere conciliación con Microsoft Graph.</p>';
   body+=block('Rutas hacia este grupo',members.get(r.descriptor)||[],relation,31,{_target:r.descriptor});
   body+=block('Grupos a los que pertenece',memberOf.get(r.descriptor)||[],relation,31,{_from:r.descriptor});
 }
 if(n===5){
   const person=people.get(id);
   if(person)body+=`<button class="link" id="person">Abrir ficha de usuario ${icon(10,16)}</button>`;
   const rows=(byUser.get(id)||[]).filter(a=>projectKey(a)===projectKey(r));
   const status=r.resolution||r.project_resolution;
   body+='<section><h3>'+esc(display(status))+'</h3><p>'+esc(reasons[status])+'</p></section>';
   if(r.matched_group_descriptor){
     const proof=rows.filter(a=>a.evidence==='membresia'&&a.group_descriptor===r.matched_group_descriptor);
     body+=block('Rutas compatibles',proof,relation,8,{_user:id,project_id:projectKey(r),_target:r.matched_group_descriptor});
   }
   const issues=(review.get(id)||[]).filter(f=>f.related===(r.project_id||r.project||'')&&['asignacion_sin_ruta','proyecto_sin_identificar','conciliar_acceso_entra'].includes(f.code));
   if(issues.length)body+=block('Pendientes de este proyecto',issues,f=>esc(f.detail),7,{subject:id,related:r.project_id||r.project||''});
   body+=block('Evidencias de este proyecto',rows,accessLine,8,{_user:id,project_id:projectKey(r)});
 }
 if(n===4)body+=relation(r);
 if(n===9){
   body+='<p class="pill">'+esc(display(r.category))+'</p>'+prop('Requiere revisión',display(r.requires_review))+prop('Sujeto',named(r.subject))+prop('Relacionado',named(r.related))+prop('Detalle',r.detail)+route(r.detail.includes(' > ')?r.detail:'');
   if(['membresia_administrativa_probable','membresia_directa'].includes(r.code))body+=linkTo(31,{_from:r.subject,_target:r.related},'Ver rutas a este grupo');
   if(r.code==='permiso_individual_sensible')body+=linkTo(6,{_owner:r.subject,resource_token:r.related,priority:'True',explicit:'Allow'},'Ver permisos explícitos');
 }
 if(n===9&&['asignacion_sin_ruta','conciliar_acceso_entra','proyecto_sin_identificar'].includes(r.code)){
   const project_id=r.code==='proyecto_sin_identificar'?(r.related?'nombre:'+r.related:''):r.related;
   body+=linkTo(8,{_user:r.subject,project_id},'Revisar evidencias');
 }
 const subject=({4:r.member_descriptor,6:r.group_descriptor,8:r.descriptor,9:r.subject})[n];
 if(subject&&identities.has(subject))body+=`<section><button class="link" id="subject">Abrir ficha · ${esc(named(subject))} ${icon(10,16)}</button></section>`;
 if([1,3,7].includes(n)&&r.descriptor)body+=`<section>${linkTo(6,{_owner:r.descriptor},'Ver ACL de este titular')}</section>`;
 const fields=n===5&&r._routes?Object.keys(r):columns[n];
 const raw=fields.map(k=>prop(k,r[k])).join('');
 body+=`<details ${[4,6,8,9].includes(n)?'open':''}><summary>Datos de la fila</summary>${raw}</details>`;
 drawer.innerHTML=`<div class="spread drawerHead"><h2 id="drawerTitle">${esc(heading)}</h2><button class="btn" id="close" aria-label="Cerrar ficha">${icon(11)}</button></div><div class="inside">${body}</div>`;
 $('close').onclick=()=>drawer.close();
 if($('person'))$('person').onclick=()=>inspect(1,people.get(id));
 if($('subject'))$('subject').onclick=()=>inspect(...identities.get(subject));
 if(!drawer.open)drawer.showModal();
 drawer.scrollTop=0;
}
document.addEventListener('click',e=>{
 const el=e.target.closest('[data-view],[data-sort],[data-row]');
 if(!e.target.closest('aside,#menu'))$('side').classList.remove('open');
 if(e.target===drawer&&e.clientX<drawer.getBoundingClientRect().left)drawer.close();
 if(!el)return;
 const d=el.dataset;
 if(d.view!==undefined){
   let filters=JSON.parse(d.filter||'{}');
   if(el.closest('.tabs')){
     const shared=['project_id','_user','project_resolution','license'];
     filters=Object.fromEntries(Object.entries(state.filters).filter(([k])=>shared.includes(k)));
   }
   go(+d.view,filters);
 }
 if(d.sort){state.dir=state.sort===d.sort?-state.dir:1;state.sort=d.sort;state.page=0;filterRows()}
 if(d.row!==undefined)inspect(views[state.id][1],visible[+d.row]);
});
document.addEventListener('keydown',e=>{
 if(e.key==='Escape')$('side').classList.remove('open');
 if(e.target.matches('circle[role]')&&['Enter',' '].includes(e.key)){
   e.preventDefault();go(+e.target.dataset.view,JSON.parse(e.target.dataset.filter));
 }
});
async function start(){
 $('org').textContent=meta.org;
 document.title=meta.org+' · Accesos de Azure DevOps';
 $('building').innerHTML=icon(14);$('stamp').textContent=dates(meta.utc);
 $('menu').innerHTML=icon(13);$('menu').onclick=()=>$('side').classList.toggle('open');
 $('local').innerHTML=icon(15,16)+'Archivo local · Solo lectura';
 if(meta.demo){$('demo').className='demo';$('demo').textContent='Datos ficticios'}
 for(const n of [1,2,3,4,5,6,7,9])await load(n);
 prepare();
 gaps=data[9].filter(f=>f.classification==='cobertura_parcial').length;
 $('coverage').className='pill '+(gaps?'orange':'green');
 $('coverage').innerHTML=gaps?icon(7,14)+'Cobertura parcial':icon(17,15)+'Sin errores de consulta';
 $('coverage').onclick=()=>go(7,gaps?{classification:'cobertura_parcial'}:queue);
 go(0);
}
start().catch(failure);
</script>
</body>
</html>'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("organizacion", help="Nombre de la organización, sin URL")
    parser.add_argument("--dias", type=int, default=90, help="Umbral de inactividad (90 por defecto)")
    parser.add_argument("--salida", type=Path, default=Path("output"), help="Carpeta base de los CSV y el HTML")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]*", args.organizacion) or args.dias < 0:
        parser.error("Usa un nombre de organización válido y días no negativos")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            pat = (os.environ.get("AZDO_PAT") or getpass.getpass("PAT de Azure DevOps (oculto): ")).strip()
        except (EOFError, getpass.GetPassWarning):
            parser.error("Usa una terminal con entrada oculta o inyecta AZDO_PAT")
    if not pat:
        parser.error("Falta el PAT")
    now = datetime.now(timezone.utc)
    folder = args.salida / now.strftime("%Y-%m-%dT%H%M%SZ")
    if folder.exists():
        folder = args.salida / now.strftime("%Y-%m-%dT%H%M%S.%fZ")
    folder.mkdir(parents=True, mode=0o700)
    logging.info("Destino: %s", folder.resolve())
    with ExitStack() as stack:
        report = Report(folder, stack, args.organizacion, now)
        api = Api(args.organizacion, pat, report)
        inventory(api, args.dias)
    logging.info("Generando el panel local")
    dashboard(folder, *report.common, args.dias)
    logging.info("Panel: %s", (folder / "dashboard.html").resolve())
    logging.info("Filas por CSV: %s", " | ".join(f"{i:02}: {report.count[i]}" for i in range(1, 10)))
    if report.errors:
        logging.warning("Cobertura parcial (%d incidencias). Consulta 09_findings.csv", report.errors)
        return 2 if api.successes else 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, KeyboardInterrupt):
        logging.error("Ejecución interrumpida o error local de archivos. Descarta la salida incompleta.")
        raise SystemExit(1)
