"""
Microsoft Purview Connector with Enhanced Error Handling
- Authentication
- Catalog asset discovery (Datamap / Atlas)
- Critical Data Element (CDE) discovery (Data Governance)

Author: Jeevika
"""

import requests
import socket

class PurviewConnector:
    def __init__(self, account_name, tenant_id, client_id, client_secret):
        self.account_name = account_name.strip()
        self.tenant_id = tenant_id.strip()
        self.client_id = client_id.strip()
        self.client_secret = client_secret.strip()

        self.token = None
        self.base_url = f"https://{self.account_name}.purview.azure.com"
        self.hostname = f"{self.account_name}.purview.azure.com"

    # =========================================================
    # DNS AND NETWORK VALIDATION
    # =========================================================
    def validate_network(self):
        """Validate DNS resolution and network connectivity"""
        try:
            # Try to resolve the hostname
            socket.gethostbyname(self.hostname)
            return True, f"DNS resolution successful for {self.hostname}"
        except socket.gaierror as e:
            return False, f"DNS resolution failed for {self.hostname}. Error: {str(e)}"
        except Exception as e:
            return False, f"Network validation failed: {str(e)}"

    def validate_account_name(self):
        """Validate Purview account name format"""
        if not self.account_name:
            return False, "Purview account name is empty"
        
        # Account name should be lowercase alphanumeric and hyphens only
        if not self.account_name.replace('-', '').isalnum():
            return False, "Invalid account name format. Use only lowercase letters, numbers, and hyphens"
        
        if len(self.account_name) < 3 or len(self.account_name) > 63:
            return False, "Account name must be between 3 and 63 characters"
        
        return True, "Account name format is valid"

    # =========================================================
    # AUTHENTICATION
    # =========================================================
    def authenticate(self, debug=False):
        """Authenticate with Azure AD"""
        # First validate account name
        valid, msg = self.validate_account_name()
        if not valid:
            return False, f"Account validation failed: {msg}"
        
        # Then check network connectivity
        valid, msg = self.validate_network()
        if not valid:
            return False, f"Network validation failed: {msg}. Please check:\n1. Purview account name is correct\n2. You have internet connectivity\n3. DNS can resolve Azure domains\n4. VPN/Firewall is not blocking access"
        
        url = f"https://login.microsoftonline.com/{self.tenant_id}/oauth2/v2.0/token"

        payload = {
            "grant_type": "client_credentials",
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "scope": "https://purview.azure.net/.default"
        }

        if debug:
            print(f"Authenticating to Azure AD for tenant: {self.tenant_id}")
            print(f"Target Purview account: {self.account_name}")

        try:
            resp = requests.post(url, data=payload, timeout=30)

            if resp.status_code != 200:
                error_detail = resp.json().get('error_description', resp.text)
                if "AADSTS700016" in error_detail:
                    return False, f"Error: Application (Client ID) not found in this Tenant. Please check that you are using the correct Tenant ID and Client ID pair. \nDataset: {error_detail}"
                return False, f"Authentication failed (HTTP {resp.status_code}): {error_detail}"

            self.token = resp.json()["access_token"]

            if debug:
                print("✅ Authentication successful")

            return True, "Authenticated successfully"
        
        except requests.exceptions.RequestException as e:
            return False, f"Authentication request failed: {str(e)}"
        except Exception as e:
            return False, f"Unexpected authentication error: {str(e)}"

    def _headers(self):
        """Get authorization headers"""
        if not self.token:
            raise Exception("Not authenticated. Call authenticate() first")
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json"
        }

    # =========================================================
    # TEST CONNECTION
    # =========================================================
    def test_connection(self, debug=False):
        """Test connection to Purview with comprehensive validation"""
        stats = {}
        
        # Step 1: Validate account name
        valid, msg = self.validate_account_name()
        stats['account_validation'] = 'OK' if valid else f'FAILED: {msg}'
        if not valid:
            return False, msg, stats
        
        # Step 2: Validate network
        valid, msg = self.validate_network()
        stats['network_validation'] = 'OK' if valid else f'FAILED: {msg}'
        if not valid:
            return False, msg, stats
        
        # Step 3: Authenticate
        success, msg = self.authenticate(debug=debug)
        stats['authentication'] = 'OK' if success else f'FAILED: {msg}'
        if not success:
            return False, msg, stats

        # Step 4: Test Catalog API
        try:
            url = f"{self.base_url}/datamap/api/search/query"
            params = {"api-version": "2023-09-01"}
            payload = {"keywords": "*", "limit": 1}

            r = requests.post(
                url,
                headers=self._headers(),
                params=params,
                json=payload,
                timeout=30
            )

            if r.status_code == 200:
                stats["catalog_access"] = "OK"
                stats["sample_assets"] = len(r.json().get("value", []))
            else:
                stats["catalog_error"] = f"HTTP {r.status_code}: {r.text[:200]}"
        except Exception as e:
            stats["catalog_error"] = str(e)

        # Step 5: Test CDE API
        try:
            url = f"{self.base_url}/datagovernance/catalog/criticalDataElements"
            params = {"api-version": "2025-09-15-preview"}

            r = requests.get(
                url,
                headers=self._headers(),
                params=params,
                timeout=30
            )

            if r.status_code == 200:
                cde_data = r.json()
                stats["cde_count"] = len(cde_data.get("value", []))
                stats["cde_access"] = "OK"
            elif r.status_code == 404:
                stats["cde_error"] = "CDE API endpoint not found (404). This Purview instance may not have Data Governance enabled"
            else:
                stats["cde_error"] = f"HTTP {r.status_code}: {r.text[:200]}"
        except Exception as e:
            stats["cde_error"] = str(e)

        return True, "Connection test completed", stats

    # =========================================================
    # SEARCH CATALOG ASSETS
    # =========================================================
    def search_assets(self, limit=100, debug=False):
        """Search catalog assets"""
        success, msg = self.authenticate(debug=debug)
        if not success:
            raise Exception(msg)

        url = f"{self.base_url}/datamap/api/search/query"
        params = {"api-version": "2023-09-01"}
        payload = {"keywords": "*", "limit": limit}

        try:
            r = requests.post(
                url,
                headers=self._headers(),
                params=params,
                json=payload,
                timeout=30
            )

            if r.status_code != 200:
                raise Exception(f"Search failed (HTTP {r.status_code}): {r.text}")

            return r.json().get("value", [])
        
        except requests.exceptions.RequestException as e:
            raise Exception(f"Search request failed: {str(e)}")

    # =========================================================
    # GET ENTITY BY GUID
    # =========================================================
    def get_entity(self, guid, debug=False):
        """Get entity details by GUID"""
        success, msg = self.authenticate(debug=debug)
        if not success:
            raise Exception(msg)

        url = f"{self.base_url}/datamap/api/atlas/v2/entity/guid/{guid}"
        params = {"api-version": "2023-09-01"}

        try:
            r = requests.get(
                url,
                headers=self._headers(),
                params=params,
                timeout=30
            )

            return r.json() if r.status_code == 200 else None
        
        except requests.exceptions.RequestException as e:
            raise Exception(f"Get entity failed: {str(e)}")

    # =========================================================
    # GET TABLE COLUMNS WITH GUIDS
    # =========================================================
    def get_table_columns_with_guids(self, guid, debug=False):
        """Get column names and their GUIDs for a given table entity GUID"""
        entity_data = self.get_entity(guid, debug)
        if not entity_data or 'entity' not in entity_data:
            return {}
            
        columns = {}
        entity = entity_data['entity']
        rel_attrs = entity.get('relationshipAttributes', {})
        
        def extract_from_rels(rel_list):
            extracted = {}
            if isinstance(rel_list, list):
                for col in rel_list:
                    if not isinstance(col, dict): continue
                    
                    name = col.get('displayText')
                    col_guid = col.get('guid')
                    
                    if not name and col_guid:
                        try:
                            col_entity = self.get_entity(col_guid, debug=False)
                            if col_entity and 'entity' in col_entity:
                                name = col_entity['entity'].get('attributes', {}).get('name')
                        except:
                            pass
                    if name and col_guid:
                        extracted[name] = col_guid
            return extracted

        for key in ['columns', 'column', 'tabular_schema_columns']:
            if key in rel_attrs:
                columns.update(extract_from_rels(rel_attrs[key]))
                
        if not columns:
            for key, rel_list in rel_attrs.items():
                if isinstance(rel_list, list):
                    column_rels = [r for r in rel_list if isinstance(r, dict) and 'column' in r.get('typeName', '').lower()]
                    if column_rels:
                        columns.update(extract_from_rels(column_rels))
                        
        if not columns and 'tabular_schema' in rel_attrs:
            schema_rel = rel_attrs['tabular_schema']
            if isinstance(schema_rel, dict) and schema_rel.get('guid'):
                try:
                    schema_entity = self.get_entity(schema_rel.get('guid'), debug=False)
                    if schema_entity and 'entity' in schema_entity:
                        schema_rel_attrs = schema_entity['entity'].get('relationshipAttributes', {})
                        if 'columns' in schema_rel_attrs:
                            columns.update(extract_from_rels(schema_rel_attrs['columns']))
                except:
                    pass

        return columns

    def get_table_columns(self, guid, debug=False):
        """Legacy compatibility wrapper for get_table_columns_with_guids"""
        return list(dict.fromkeys(self.get_table_columns_with_guids(guid, debug).keys()))

    # =========================================================
    # GET COLLECTIONS
    # =========================================================
    def get_collections(self, debug=False):
        """Get all collections in the Purview account"""
        success, msg = self.authenticate(debug=debug)
        if not success:
            raise Exception(f"Authentication failed: {msg}")

        url = f"{self.base_url}/account/collections"
        params = {"api-version": "2019-11-01-preview"}

        try:
            r = requests.get(
                url,
                headers=self._headers(),
                params=params,
                timeout=30
            )

            if r.status_code != 200:
                raise Exception(f"Failed to fetch collections (HTTP {r.status_code}): {r.text[:200]}")

            return r.json().get("value", [])
        
        except requests.exceptions.RequestException as e:
            raise Exception(f"Get collections failed: {str(e)}")

    # =========================================================
    # GET GLOSSARIES
    # =========================================================
    def get_glossaries(self, debug=False):
        """Get all glossaries in the Purview account"""
        success, msg = self.authenticate(debug=debug)
        if not success:
            raise Exception(f"Authentication failed: {msg}")

        url = f"{self.base_url}/datamap/api/atlas/v2/glossary"
        
        try:
            r = requests.get(url, headers=self._headers(), timeout=30)
            if r.status_code != 200:
                raise Exception(f"Failed to fetch glossaries (HTTP {r.status_code}): {r.text[:200]}")
            return r.json()
        except requests.exceptions.RequestException as e:
            raise Exception(f"Get glossaries failed: {str(e)}")

    def get_all_glossary_terms(self, glossary_guid, debug=False):
        """Get all terms in a glossary directly from Atlas API"""
        success, msg = self.authenticate(debug=debug)
        if not success:
            return []

        url = f"{self.base_url}/datamap/api/atlas/v2/glossary/{glossary_guid}/terms"
        try:
            r = requests.get(url, headers=self._headers(), timeout=30)
            if r.status_code == 200:
                return r.json()
            return []
        except Exception:
            return []

    def get_glossary_terms(self, glossary_guid, debug=False):
        """GET https://<purview-account>.purview.azure.com/datamap/api/atlas/v2/glossary/{glossaryGuid}/terms"""
        success, msg = self.authenticate(debug=debug)
        if not success:
            raise Exception(f"401 Authentication/token problem: {msg}")

        url = f"{self.base_url}/datamap/api/atlas/v2/glossary/{glossary_guid}/terms"
        try:
            r = requests.get(url, headers=self._headers(), timeout=30)
            print(f"Purview glossary terms API response: {r.status_code}")
            if r.status_code == 200:
                return r.json()
            elif r.status_code == 401:
                raise Exception(f"401 Authentication problem: {r.text[:300]}")
            elif r.status_code == 403:
                raise Exception(f"403 Permission problem: {r.text[:300]}")
            elif r.status_code == 404:
                raise Exception(f"404 Glossary GUID '{glossary_guid}' not found: {r.text[:300]}")
            else:
                raise Exception(f"HTTP {r.status_code}: {r.text[:300]}")
        except requests.exceptions.RequestException as e:
            raise Exception(f"Fetch glossary terms failed: {str(e)}")

    # =========================================================
    # CREATE GLOSSARY TERM
    # =========================================================
    def create_glossary_term(self, name, description, glossary_guid, long_description=None, status="Approved", debug=False):
        """Create a new glossary term in Purview via Datamap Atlas REST API"""
        print(f"Creating glossary term in Purview: '{name}' (Glossary GUID: {glossary_guid})...")
        success, msg = self.authenticate(debug=debug)
        if not success:
            print(f"Purview glossary API response: 401 (Authentication failed: {msg})")
            raise Exception(f"401 Authentication/token problem: {msg}")

        url = f"{self.base_url}/datamap/api/atlas/v2/glossary/term"
        
        payload = {
            "name": name,
            "shortDescription": description,
            "longDescription": long_description if long_description else description,
            "status": status,
            "anchor": {
                "glossaryGuid": glossary_guid
            }
        }

        try:
            r = requests.post(url, headers=self._headers(), params={"api-version": "2023-09-01"}, json=payload, timeout=30)
            print(f"Purview glossary API response: {r.status_code}")
            
            if r.status_code in (200, 201):
                res_data = r.json()
                term_guid = res_data.get("guid") if isinstance(res_data, dict) else None
                print(f"Purview term created successfully: {term_guid}")
                return res_data
            elif r.status_code == 409:
                print(f"Purview glossary API response: 409 (Term '{name}' already exists in Purview)")
                existing_guid = self.get_term_by_name(name, glossary_guid=glossary_guid)
                print(f"Purview term existing GUID retrieved: {existing_guid}")
                return {"guid": existing_guid, "status": "already_exists"}
            elif r.status_code == 400:
                err = f"400 Invalid request/payload: {r.text[:300]}"
                print(f"Purview glossary API response: {err}")
                raise Exception(err)
            elif r.status_code == 401:
                err = f"401 Authentication/token problem: {r.text[:300]}"
                print(f"Purview glossary API response: {err}")
                raise Exception(err)
            elif r.status_code == 403:
                err = f"403 Purview permission problem: {r.text[:300]}"
                print(f"Purview glossary API response: {err}")
                raise Exception(err)
            elif r.status_code == 404:
                err = f"404 Incorrect Purview endpoint or Glossary GUID '{glossary_guid}': {r.text[:300]}"
                print(f"Purview glossary API response: {err}")
                raise Exception(err)
            elif r.status_code >= 500:
                err = f"{r.status_code} Purview service error: {r.text[:300]}"
                print(f"Purview glossary API response: {err}")
                raise Exception(err)
            else:
                err = f"HTTP {r.status_code} error from Purview: {r.text[:300]}"
                print(f"Purview glossary API response: {err}")
                raise Exception(err)

        except requests.exceptions.RequestException as e:
            err = f"Request Exception connecting to Purview: {str(e)}"
            print(f"Purview glossary API response: {err}")
            raise Exception(err)

    def update_glossary_term(self, term_guid, name, description, glossary_guid, debug=False):
        """Update an existing glossary term in Purview (partial endpoint with fallback).
        description=None leaves the term's current description untouched."""
        success, msg = self.authenticate(debug=debug)
        if not success:
            raise Exception(f"Authentication failed: {msg}")

        # Try exact user-specified partial update endpoint: PUT /datamap/api/atlas/v2/glossary/term/{termId}/partial?api-version=2023-09-01
        url_partial = f"{self.base_url}/datamap/api/atlas/v2/glossary/term/{term_guid}/partial"
        params = {"api-version": "2023-09-01"}
        payload_partial = {"name": name}
        if description is not None:
            payload_partial["shortDescription"] = description

        try:
            r = requests.put(url_partial, headers=self._headers(), params=params, json=payload_partial, timeout=30)
            if r.status_code in (200, 201, 204):
                return r.json() if r.text else True
        except Exception:
            pass

        # A full PUT replaces the whole term, so it can't leave the description untouched
        if description is None:
            raise Exception(f"Failed to update term '{name}': partial update was rejected")

        # Fallback to standard term update endpoint
        url_full = f"{self.base_url}/datamap/api/atlas/v2/glossary/term/{term_guid}"
        payload_full = {
            "guid": term_guid,
            "name": name,
            "shortDescription": description,
            "anchor": {"glossaryGuid": glossary_guid},
        }
        try:
            r = requests.put(url_full, headers=self._headers(), json=payload_full, timeout=30)
            if r.status_code not in (200, 201):
                raise Exception(f"Failed to update term '{name}' (HTTP {r.status_code}): {r.text[:500]}")
            return r.json()
        except requests.exceptions.RequestException as e:
            raise Exception(f"Update glossary term failed: {str(e)}")

    def search_entity_by_name(self, column_name, debug=False):
        """Search Purview for an entity whose qualifiedName or name matches column_name."""
        success, msg = self.authenticate(debug=debug)
        if not success:
            return None
        url = f"{self.base_url}/datamap/api/search/query"
        params = {"api-version": "2023-09-01"}
        payload = {"keywords": column_name, "limit": 10}
        try:
            r = requests.post(url, headers=self._headers(), params=params, json=payload, timeout=30)
            if r.status_code == 200:
                for item in r.json().get("value", []):
                    item_name = (item.get("name") or item.get("qualifiedName") or "").split(".")[-1].upper()
                    if item_name == column_name.upper():
                        return item.get("id")
            return None
        except Exception:
            return None

    def find_tables_by_name(self, table_name, debug=False):
        """All table entities whose name is exactly table_name → [{id, qualifiedName, entityType}]."""
        success, msg = self.authenticate(debug=debug)
        if not success:
            raise Exception(f"Authentication failed: {msg}")
        url = f"{self.base_url}/datamap/api/search/query"
        params = {"api-version": "2023-09-01"}
        payload = {"keywords": table_name, "limit": 50}
        r = requests.post(url, headers=self._headers(), params=params, json=payload, timeout=30)
        if r.status_code != 200:
            raise Exception(f"Purview search failed (HTTP {r.status_code}): {r.text[:300]}")
        return [
            {"id": v.get("id"), "qualifiedName": v.get("qualifiedName", ""), "entityType": v.get("entityType", "")}
            for v in r.json().get("value", [])
            if (v.get("name") or "").upper() == table_name.upper() and "table" in (v.get("entityType") or "").lower()
        ]

    def get_term_by_name(self, term_name, glossary_guid=None, debug=False):
        """Search for a glossary term by its exact name and return its GUID"""
        success, msg = self.authenticate(debug=debug)
        if not success:
            raise Exception(f"Authentication failed: {msg}")

        url = f"{self.base_url}/datamap/api/search/query"
        params = {"api-version": "2023-09-01"}
        payload = {
            "keywords": term_name,
            "limit": 10,
            "filter": {"entityType": "AtlasGlossaryTerm"}
        }

        try:
            r = requests.post(url, headers=self._headers(), params=params, json=payload, timeout=30)
            if r.status_code == 200:
                results = r.json().get('value', [])
                for res in results:
                    if res.get('name', '').lower() == term_name.lower():
                        return res.get('id')
        except requests.exceptions.RequestException:
            pass

        if glossary_guid:
            terms = self.get_all_glossary_terms(glossary_guid)
            for t in terms:
                if isinstance(t, dict) and t.get('name', '').lower() == term_name.lower():
                    return t.get('termGuid') or t.get('guid')

        return None

    def assign_term_to_entity(self, term_guid, entity_guid, debug=False):
        """Assign an existing glossary term to an entity with multiple Purview API fallbacks"""
        success, msg = self.authenticate(debug=debug)
        if not success:
            raise Exception(f"Authentication failed: {msg}")

        headers = self._headers()
        params = {"api-version": "2023-09-01"}
        self.last_error = ""

        # The term must be linked as a glossary-term assignment (AtlasGlossarySemanticAssignment),
        # which Purview shows under the asset's "Glossary terms". Never fall back to re-saving the
        # whole entity: a full PUT of the GET payload resubmits every relationship on the asset
        # and can attach the term as some other relationship type instead.
        target = (self.get_entity(entity_guid) or {}).get("entity") or {}
        target_type = target.get("typeName") or ""
        if not target_type:
            self.last_error = f"asset {entity_guid} was not found in Purview"
            return False
        if target_type.startswith("AtlasGlossary"):
            self.last_error = f"target {entity_guid} is a {target_type}, not a data asset"
            return False
        if self._entity_has_term(entity_guid, term_guid):
            return True

        attempts = [
            # Method 1: documented term → assigned entities endpoint
            ("post", f"{self.base_url}/datamap/api/atlas/v2/glossary/terms/{term_guid}/assignedEntities",
             [{"guid": entity_guid}]),
            # Method 2: create the semantic-assignment relationship explicitly
            ("post", f"{self.base_url}/datamap/api/atlas/v2/relationship",
             {"typeName": "AtlasGlossarySemanticAssignment",
              "end1": {"guid": term_guid, "typeName": "AtlasGlossaryTerm"},
              "end2": {"guid": entity_guid, "typeName": target_type}}),
        ]
        errors = []
        for method, url, payload in attempts:
            try:
                r = requests.request(method, url, headers=headers, params=params, json=payload, timeout=30)
                if r.status_code in (200, 201, 204):
                    if self._entity_has_term(entity_guid, term_guid):
                        return True
                    errors.append(f"{url.rsplit('/', 1)[-1]}: accepted but the term is not on the asset's glossary terms")
                else:
                    errors.append(f"{url.rsplit('/', 1)[-1]}: HTTP {r.status_code}: {r.text[:300]}")
            except Exception as e:
                errors.append(f"{url.rsplit('/', 1)[-1]}: {e}")

        self.last_error = " | ".join(errors)
        return False

    # =========================================================
    # UNIFIED CATALOG (governance-domain glossary terms)
    # =========================================================
    UC_API_VERSION = "2025-09-15-preview"
    # Data Columns (each column has its own Unified Catalog id) arrived in this version
    UC_COLUMNS_API_VERSION = "2026-03-20-preview"

    def _uc(self, method, path, params=None, json=None, version=None):
        """Call the Unified Catalog API; returns the response (caller checks status)."""
        return requests.request(
            method, f"{self.base_url}/datagovernance/catalog/{path}", headers=self._headers(),
            params={"api-version": version or self.UC_API_VERSION, **(params or {})}, json=json, timeout=30)

    def _uc_paged(self, path, params=None):
        out, skip = [], 0
        while True:
            r = self._uc("get", path, {**(params or {}), "skip": skip, "top": 100})
            if r.status_code != 200:
                raise Exception(f"Unified Catalog {path} failed (HTTP {r.status_code}): {r.text[:300]}")
            vals = r.json().get("value", [])
            out += vals
            skip += len(vals)
            if not vals or not r.json().get("nextLink"):
                return out

    def get_governance_domains(self):
        """Governance domains → [{id, name, status, type}], sorted by name."""
        ok, msg = self.authenticate()
        if not ok:
            raise Exception(f"Authentication failed: {msg}")
        doms = self._uc_paged("businessdomains")
        return sorted(({k: d.get(k) for k in ("id", "name", "status", "type")} for d in doms),
                      key=lambda d: (d["name"] or "").lower())

    def find_domain_term(self, name, domain_id):
        """The governance-domain term with exactly this name (case-insensitive), or None."""
        for t in self._uc_paged("terms", {"domainId": domain_id, "keyword": name}):
            if (t.get("name") or "").strip().lower() == name.strip().lower() and t.get("domain") == domain_id:
                return t
        return None

    def resolve_owner_id(self, owner):
        """
        Entra object ID for an owner given as an object ID (returned as is) or an email / UPN
        (looked up in Microsoft Graph, which needs the app permission User.Read.All).
        """
        import re as _re
        owner = (owner or "").strip()
        if _re.fullmatch(r"[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}", owner):
            return owner.lower()
        tok = requests.post(
            f"https://login.microsoftonline.com/{self.tenant_id}/oauth2/v2.0/token",
            data={"grant_type": "client_credentials", "client_id": self.client_id,
                  "client_secret": self.client_secret, "scope": "https://graph.microsoft.com/.default"},
            timeout=30)
        if tok.status_code != 200:
            raise Exception(f"couldn't sign in to Microsoft Graph to look up owner '{owner}'")
        r = requests.get(f"https://graph.microsoft.com/v1.0/users/{requests.utils.quote(owner)}",
                         headers={"Authorization": "Bearer " + tok.json()["access_token"]},
                         params={"$select": "id"}, timeout=30)
        if r.status_code == 200:
            return r.json()["id"]
        if r.status_code == 404:
            raise Exception(f"no user '{owner}' was found in this tenant")
        raise Exception(f"couldn't look up owner '{owner}' by email (HTTP {r.status_code}). Enter the owner's "
                        "Entra object ID instead, or grant the app the Microsoft Graph permission User.Read.All")

    def create_domain_term(self, name, description, domain_id, status="PUBLISHED", owners=None):
        """Create a glossary term in a governance domain → term dict.
        owners: [{"id": <Entra object ID>, "description": <name>}]"""
        import uuid
        payload = {"id": str(uuid.uuid4()), "name": name, "domain": domain_id,
                   "status": status, "description": description or ""}
        if owners:
            payload["contacts"] = {"owner": owners}
        r = self._uc("post", "terms", json=payload)
        if r.status_code not in (200, 201):
            raise Exception(f"creating term '{name}' in the governance domain failed (HTTP {r.status_code}): {r.text[:300]}")
        return r.json()

    def update_domain_term(self, term, description=None, owners=None):
        """Replace a governance-domain term's description and/or owners (full PUT of the term).
        None leaves that part as it is."""
        body = {k: v for k, v in term.items() if k != "systemData"}
        if description is not None:
            body["description"] = description
        if owners is not None:
            body["contacts"] = {**(body.get("contacts") or {}), "owner": owners}
        r = self._uc("put", f"terms/{term['id']}", json=body)
        if r.status_code not in (200, 201):
            raise Exception(f"updating term '{term.get('name')}' failed (HTTP {r.status_code}): {r.text[:300]}")
        return r.json()

    def update_domain_term_description(self, term, description):
        return self.update_domain_term(term, description=description)

    def get_uc_column_id(self, column_guid, table_guid=None):
        """
        Unified Catalog data-column id for a Data Map column GUID, or None when the column is
        not in the catalog (sets last_error when the lookup itself fails). A data column's own
        id differs from its Data Map GUID, which is kept in source.columnId.
        """
        filters = [{"sourceColumnId": {"eq": column_guid}}]
        if table_guid and table_guid != column_guid:
            filters.append({"sourceAssetId": {"eq": table_guid}})      # all columns of the table
        for flt in filters:
            skip = 0
            while True:
                r = self._uc("post", "dataColumns/query", version=self.UC_COLUMNS_API_VERSION,
                             json={"filter": flt, "includingOrphans": True, "includeColumnDetails": True,
                                   "skip": skip, "top": 100})
                if r.status_code != 200:
                    self.last_error = f"data column lookup failed (HTTP {r.status_code}): {r.text[:300]}"
                    break
                vals = r.json().get("value", [])
                for col in vals:
                    if (col.get("source") or {}).get("columnId") == column_guid:
                        return col.get("id")
                skip += len(vals)
                if not vals or not r.json().get("nextLink"):
                    break
        return None

    def _uc_related_ids(self, path, entity_type, version):
        """Ids of the entities of one type related to a catalog entity (follows paging)."""
        ids, skip = set(), 0
        while True:
            r = self._uc("get", f"{path}/relationships", {"entityType": entity_type, "skip": skip, "top": 100},
                         version=version)
            if r.status_code != 200:
                return ids
            vals = r.json().get("value", [])
            ids |= {x.get("entityId") for x in vals}
            skip += len(vals)
            if not vals or not r.json().get("nextLink"):
                return ids

    def link_domain_term_to_column(self, term_id, column_guid, note="", table_guid=None):
        """
        Link a governance-domain term to a column (Data Map column GUID), so it shows on the
        column. Returns True only when the link reads back from the term (sets last_error
        otherwise).

        First the column's Unified Catalog data-column id is looked up and linked with the
        2026-03-20-preview API. If the column isn't in the catalog, the older link with the
        Data Map GUID is tried, which Purview keeps only when the tenant has asset curation on.
        """
        self.last_error = ""
        errors = []
        uc_column = self.get_uc_column_id(column_guid, table_guid)
        if uc_column:
            v = self.UC_COLUMNS_API_VERSION

            def _linked():
                return (uc_column in self._uc_related_ids(f"terms/{term_id}", "DATACOLUMN", v)
                        or term_id in self._uc_related_ids(f"dataColumns/{uc_column}", "TERM", v))
            if _linked():
                return True
            r = self._uc("post", f"terms/{term_id}/relationships", {"entityType": "DATACOLUMN"}, version=v,
                         json={"entityId": uc_column, "relationshipType": "Related", "description": note})
            if r.status_code in (200, 201) and _linked():
                return True
            errors.append(f"data column {uc_column}: HTTP {r.status_code}: {r.text[:300]}"
                          if r.status_code not in (200, 201) else
                          f"data column {uc_column}: accepted but the link does not read back")
        else:
            errors.append(self.last_error or "the column is not a data column in the Unified Catalog")

        def _linked_old():
            r = self._uc("get", f"terms/{term_id}/relationships", {"entityType": "DATACOLUMN"})
            return r.status_code == 200 and column_guid in {x.get("entityId") for x in r.json().get("value", [])}
        if _linked_old():
            return True
        self._uc("post", f"terms/{term_id}/relationships", {"entityType": "DATACOLUMN"},
                 json={"entityId": column_guid, "relationshipType": "Related", "description": note})
        if _linked_old():
            return True
        self.last_error = " | ".join(errors + ["Data Map column link not kept (asset curation off?)"])
        return False

    def get_uc_asset_id(self, datamap_guid):
        """Unified Catalog data-asset id for a Data Map entity GUID, or None if it isn't in the catalog."""
        r = self._uc("post", "dataAssets/query", json={"sourceAssetIds": [datamap_guid]})
        if r.status_code != 200:
            raise Exception(f"Unified Catalog asset lookup failed (HTTP {r.status_code}): {r.text[:300]}")
        hits = [a for a in r.json().get("value", []) if (a.get("source") or {}).get("assetId") == datamap_guid]
        return hits[0]["id"] if hits else None

    def _uc_term_asset_ids(self, term_id):
        r = self._uc("get", f"terms/{term_id}/relationships", {"entityType": "DATAASSET"})
        return {x.get("entityId") for x in r.json().get("value", [])} if r.status_code == 200 else set()

    def link_domain_term_to_asset(self, term_id, uc_asset_id, note=""):
        """
        Link a governance-domain term to a Unified Catalog data asset. Returns True only when
        the link is readable back from the term (sets last_error otherwise).
        """
        self.last_error = ""
        if uc_asset_id in self._uc_term_asset_ids(term_id):
            return True
        r = self._uc("post", f"terms/{term_id}/relationships", {"entityType": "DATAASSET"},
                     json={"entityId": uc_asset_id, "relationshipType": "Related", "description": note})
        if r.status_code not in (200, 201):
            self.last_error = f"HTTP {r.status_code}: {r.text[:300]}"
            return False
        if uc_asset_id not in self._uc_term_asset_ids(term_id):
            self.last_error = "Purview accepted the link but it is not on the term's data assets"
            return False
        return True

    def _entity_has_term(self, entity_guid, term_guid):
        """True when term_guid is an active glossary term (meanings) on the entity."""
        try:
            return any(t["guid"] == term_guid for t in self.get_entity_glossary_state(entity_guid)["terms"])
        except Exception:
            return False



    def unassign_term_from_entity(self, term_guid, entity_guid, debug=False):
        """Remove an existing glossary term assignment from an entity"""
        success, msg = self.authenticate(debug=debug)
        if not success:
            raise Exception(f"Authentication failed: {msg}")

        # Step 1: Fetch the term to discover the relationship GUID
        url_get = f"{self.base_url}/datamap/api/atlas/v2/glossary/term/{term_guid}"
        payload = [{"guid": entity_guid}]
        try:
            r = requests.get(url_get, headers=self._headers(), params={"api-version": "2023-09-01"}, timeout=30)
            if r.status_code == 200:
                term_data = r.json()
                assigned = term_data.get('assignedEntities', [])
                for rel in assigned:
                    if rel.get('guid') == entity_guid and 'relationshipGuid' in rel:
                        payload = [{
                            "guid": entity_guid,
                            "relationshipGuid": rel['relationshipGuid']
                        }]
                        break
        except Exception:
            pass

        url = f"{self.base_url}/datamap/api/atlas/v2/glossary/terms/{term_guid}/assignedEntities"

        try:
            r = requests.delete(url, headers=self._headers(), params={"api-version": "2023-09-01"}, json=payload, timeout=30)
            if r.status_code not in (200, 204):
                raise Exception(f"Failed to unassign term (HTTP {r.status_code}): {r.text[:500]}")
            return True
        except requests.exceptions.RequestException as e:
            raise Exception(f"Unassign term failed: {str(e)}")

    def update_entity_description(self, entity_guid, description, debug=False):
        """Update the userDescription of an entity using partial attribute update"""
        success, msg = self.authenticate(debug=debug)
        if not success:
            raise Exception(f"Authentication failed: {msg}")

        url = f"{self.base_url}/datamap/api/atlas/v2/entity/guid/{entity_guid}"
        params = {"name": "userDescription"}
        
        # Payload is just the raw string enclosed in quotes
        import json
        payload = json.dumps(description)
        
        try:
            r = requests.put(url, headers=self._headers(), params=params, data=payload, timeout=30)
            
            # If userDescription fails, fallback to standard description
            if r.status_code not in (200, 204):
                params = {"name": "description"}
                r = requests.put(url, headers=self._headers(), params=params, data=payload, timeout=30)
                
            if r.status_code not in (200, 204):
                raise Exception(f"Failed to update description (HTTP {r.status_code}): {r.text[:500]}")
            return True
        except requests.exceptions.RequestException as e:
            raise Exception(f"Update description failed: {str(e)}")

    def delete_glossary_term(self, term_guid, debug=False):
        """Delete a glossary term by its GUID"""
        success, msg = self.authenticate(debug=debug)
        if not success:
            raise Exception(f"Authentication failed: {msg}")

        url = f"{self.base_url}/datamap/api/atlas/v2/glossary/term/{term_guid}"

        try:
            r = requests.delete(url, headers=self._headers(), timeout=30)
            if r.status_code not in (200, 204):
                raise Exception(f"Failed to delete term (HTTP {r.status_code}): {r.text[:500]}")
            return True
        except requests.exceptions.RequestException as e:
            raise Exception(f"Delete term failed: {str(e)}")

    def add_classification_to_entity(self, entity_guid, classification_name, debug=False):
        """Add a classification to an entity. Creates the classification type if it doesn't exist."""
        success, msg = self.authenticate(debug=debug)
        if not success:
            raise Exception(f"Authentication failed: {msg}")

        # Step 1: Ensure the classification type exists in Purview
        self._ensure_classification_type(classification_name)

        # Step 2: Apply classification to entity
        url = f"{self.base_url}/datamap/api/atlas/v2/entity/guid/{entity_guid}/classifications"
        payload = [{"typeName": classification_name}]

        self.last_error = ""
        try:
            r = requests.post(url, headers=self._headers(), json=payload, timeout=30)
            if r.status_code not in (200, 201, 204):
                if "already" in r.text.lower():
                    return True
                # Try alternate: bulk classification
                url2 = f"{self.base_url}/datamap/api/atlas/v2/entity/bulk/classification"
                payload2 = {
                    "classification": {"typeName": classification_name},
                    "entityGuids": [entity_guid]
                }
                r2 = requests.post(url2, headers=self._headers(), json=payload2, timeout=30)
                if r2.status_code not in (200, 201, 204):
                    if "already" in r2.text.lower():
                        return True
                    self.last_error = f"HTTP {r2.status_code}: {r2.text[:300]}"
                    return False
            return True
        except Exception as e:
            self.last_error = str(e)
            return False

    def remove_classification_from_entity(self, entity_guid, classification_name, debug=False):
        """Remove one classification from an entity. Returns True on success (sets last_error otherwise)."""
        success, msg = self.authenticate(debug=debug)
        if not success:
            raise Exception(f"Authentication failed: {msg}")
        url = f"{self.base_url}/datamap/api/atlas/v2/entity/guid/{entity_guid}/classification/{requests.utils.quote(classification_name, safe='')}"
        self.last_error = ""
        try:
            r = requests.delete(url, headers=self._headers(), timeout=30)
            if r.status_code in (200, 204):
                return True
            self.last_error = f"HTTP {r.status_code}: {r.text[:300]}"
        except Exception as e:
            self.last_error = str(e)
        return False

    def get_entity_glossary_state(self, entity_guid, debug=False):
        """
        What an entity currently carries in Purview:
        {"terms": [{"guid", "name"}], "classifications": [names], "description": str}
        """
        data = self.get_entity(entity_guid, debug=debug) or {}
        entity = data.get("entity") or {}
        attrs = entity.get("attributes") or {}
        meanings = (entity.get("relationshipAttributes") or {}).get("meanings") or []
        return {
            "terms": [{"guid": m.get("guid"), "name": m.get("displayText") or ""}
                      for m in meanings
                      if isinstance(m, dict) and m.get("relationshipStatus", "ACTIVE") == "ACTIVE"],
            "classifications": [c.get("typeName") for c in entity.get("classifications") or [] if c.get("typeName")],
            "description": attrs.get("userDescription") or attrs.get("description") or "",
        }

    def _ensure_classification_type(self, classification_name):
        """Create the classification type in Purview if it doesn't already exist."""
        url = f"{self.base_url}/datamap/api/atlas/v2/types/typedefs"
        payload = {
            "classificationDefs": [{
                "name": classification_name,
                "description": f"Data classification: {classification_name}",
                "category": "CLASSIFICATION",
                "superTypes": [],
                "attributeDefs": []
            }]
        }
        try:
            r = requests.post(url, headers=self._headers(), json=payload, timeout=30)
            # 409 = already exists, that's fine
            return r.status_code in (200, 201, 409)
        except Exception:
            return False

    def get_classification_types(self, debug=False):
        """Fetch all classification type names registered in Purview."""
        success, msg = self.authenticate(debug=debug)
        if not success:
            return []

        names = []

        # Method 1: Get all type definitions and filter for classifications
        url = f"{self.base_url}/datamap/api/atlas/v2/types/typedefs"
        try:
            r = requests.get(url, headers=self._headers(), timeout=30)
            if r.status_code == 200:
                data = r.json()
                defs = data.get("classificationDefs", [])
                names = [d["name"] for d in defs if d.get("name")]
        except Exception:
            pass

        # Method 2: If empty, try headers endpoint
        if not names:
            url2 = f"{self.base_url}/datamap/api/atlas/v2/types/typedefs/headers"
            try:
                r2 = requests.get(url2, headers=self._headers(), timeout=30)
                if r2.status_code == 200:
                    headers_list = r2.json()
                    names = [h["name"] for h in headers_list
                             if h.get("category") == "CLASSIFICATION" and h.get("name")]
            except Exception:
                pass

        # Method 3: Try search-based approach for Microsoft built-in classifications
        if not names:
            url3 = f"{self.base_url}/datamap/api/search/query"
            params3 = {"api-version": "2023-09-01"}
            payload3 = {"keywords": "MICROSOFT", "limit": 100, "filter": {"entityType": "AtlasClassification"}}
            try:
                r3 = requests.post(url3, headers=self._headers(), params=params3, json=payload3, timeout=30)
                if r3.status_code == 200:
                    for item in r3.json().get("value", []):
                        n = item.get("name") or item.get("qualifiedName", "")
                        if n:
                            names.append(n)
            except Exception:
                pass

        # Sort and deduplicate
        return sorted(set(names))

    # =========================================================
    # FETCH CRITICAL DATA ELEMENTS
    # =========================================================
    def fetch_cdes(self, debug=False):
        """Fetch Critical Data Elements from Purview Data Governance"""
        success, msg = self.authenticate(debug=debug)
        if not success:
            raise Exception(f"Authentication failed: {msg}")

        url = f"{self.base_url}/datagovernance/catalog/criticalDataElements"
        params = {"api-version": "2025-09-15-preview"}

        if debug:
            print(f"Fetching CDEs from: {url}")
            print(f"Parameters: {params}")

        try:
            r = requests.get(
                url,
                headers=self._headers(),
                params=params,
                timeout=30
            )

            if debug:
                print(f"Response status: {r.status_code}")
                print(f"Response headers: {dict(r.headers)}")
                print(f"Response body (first 500 chars): {r.text[:500]}")

            if r.status_code == 404:
                raise Exception("CDE API endpoint not found (404). This Purview instance may not have Data Governance enabled or the API version may be incorrect")
            
            if r.status_code != 200:
                raise Exception(f"Failed to fetch CDEs (HTTP {r.status_code}): {r.text[:500]}")

            cdes = []
            response_data = r.json()
            
            if debug:
                print(f"Response data keys: {response_data.keys()}")
                print(f"Number of CDEs found: {len(response_data.get('value', []))}")
            
            for item in response_data.get("value", []):
                if isinstance(item, dict):
                    cdes.append(self._map_cde(item))
                else:
                    cdes.append({
                        "id": None,
                        "name": str(item),
                        "description": "",
                        "domain": "Reference",
                        "status": "Active",
                        "owner": None,
                        "steward": None,
                        "sourceSystem": "Purview"
                    })

            return cdes
        
        except requests.exceptions.ConnectionError as e:
            raise Exception(f"Connection error: {str(e)}. Please check:\n1. Purview account name is correct\n2. Network connectivity to Azure\n3. VPN/Firewall settings")
        except requests.exceptions.Timeout as e:
            raise Exception(f"Request timeout: {str(e)}. The Purview service may be slow or unavailable")
        except requests.exceptions.RequestException as e:
            raise Exception(f"Request failed: {str(e)}")

    # =========================================================
    # SAFE CDE MAPPING
    # =========================================================
    def _map_cde(self, cde):
        """Map Purview CDE to standard format"""
        domain = cde.get("domain")
    
        if isinstance(domain, dict):
            domain_name = domain.get("name", "Reference")
        elif isinstance(domain, str):
            # Check if it looks like a UUID (len 36, contains dashes)
            if len(domain) == 36 and '-' in domain:
                # Try to infer from name/description
                domain_name = self._infer_domain(cde.get("name"), cde.get("description"))
            else:
                domain_name = domain
        else:
            # Try to infer from name/description
            domain_name = self._infer_domain(cde.get("name"), cde.get("description"))
    
        return {
            "id": cde.get("id"),
            "name": cde.get("name", "Unnamed CDE"),
            "description": self._clean_html(cde.get("description", "")),
            "definition": self._clean_html(cde.get("description", "")),
            "domain": domain_name,
            "status": cde.get("status", "Active"),
            "owner": self._get_contact(cde, "owners"),
            "steward": self._get_contact(cde, "dataStewards"),
            "sourceSystem": "Purview",
            # Default risk scores
            "businessImpact": 3,
            "regulatoryCompliance": 3,
            "dataQualityRisk": 3,
            "securityRisk": 3,
            "systemComplexity": 3,
            "recoveryDifficulty": 3,
            "dataType": cde.get("dataType", ""),
            "downstreamSystems": "",
            "regulatory": "",
            "assessmentDate": "",
            "notes": "Imported from Microsoft Purview"
        }

    def _clean_html(self, text):
        """Remove HTML tags from text"""
        if not text:
            return ""
        import re
        clean = re.compile('<.*?>')
        return re.sub(clean, '', str(text))

    def _infer_domain(self, name, description):
        """Infer domain based on keywords in name and description"""
        text = (str(name) + " " + str(description)).lower()
        
        keywords = {
            'Healthcare': ['patient', 'doctor', 'hospital', 'medical', 'drug', 'treatment', 'diagnosis', 'clinical', 'provider', 'health'],
            'Finance / Banking': ['account', 'bank', 'credit', 'tax', 'transaction', 'payment', 'balance', 'loan', 'gl', 'ledger', 'financial', 'finance', 'wealth'],
            'Retail / E-Commerce': ['customer', 'product', 'order', 'sale', 'store', 'inventory', 'price', 'item', 'sku', 'market', 'shop', 'cart', 'merchant'],
            'Insurance': ['policy', 'claim', 'premium', 'coverage', 'underwriter', 'risk'],
            'Manufacturing': ['plant', 'factory', 'machine', 'production', 'assembly', 'supply', 'material'],
            'Energy / Utilities': ['grid', 'power', 'oil', 'gas', 'renewable', 'utility', 'energy', 'electric', 'water'],
            'Government': ['citizen', 'regulation', 'law', 'compliance', 'agency', 'gov', 'public'],
            'General': ['reference', 'master', 'dimension', 'lookup', 'code', 'common']
        }
        
        for domain, keys in keywords.items():
            for key in keys:
                if key in text:
                    return domain
                    
        return "General"

    def _get_contact(self, cde, role):
        """Safely extract contact information"""
        try:
            contacts = cde.get("contacts", {}).get(role, [])
            if isinstance(contacts, list) and contacts:
                contact = contacts[0]
                if isinstance(contact, dict):
                    return contact.get("displayName") or contact.get("name") or contact.get("email")
                return str(contact)
            return None
        except Exception:
            return None
